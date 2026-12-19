import os

_TEST_ENV = {
    "APP_ENV": "test",
    "DB_HOST": "localhost",
    "DB_PORT": "5432",
    "DB_NAME": "diwan",
    "DB_USER": "diwan",
    "DB_PASSWORD": "diwan",
    "MYSQL_URL": "mysql://diwan:diwan@localhost:3306/diwan",
    "MONGO_HOST": "localhost",
    "MONGO_PORT": "27017",
    "MONGO_DB": "diwan",
    "MONGO_USER": "diwan",
    "MONGO_PASSWORD": "diwan",
    "MONGO_URI": "mongodb://localhost:27017/diwan",
    "REDIS_HOST": "localhost",
    "REDIS_PORT": "6379",
    "REDIS_URL": "redis://localhost:6379",
    "DWARPAL_API_URL": "http://localhost:3001",
    "DWARPAL_SYSTEM_TOKEN": "test-token",
    "DARBAR_APP_URL": "http://localhost:3000",
    "CORS_ORIGINS": "http://localhost:3000",
    "FYERS_APP_ID": "test-fyers",
    "WATCHLIST": "RELIANCE,TCS",
}

for key, value in _TEST_ENV.items():
    os.environ.setdefault(key, value)
