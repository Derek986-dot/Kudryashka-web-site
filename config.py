import os


class Config:
    MYSQL_HOST = 'localhost'
    MYSQL_USER = 'Kaban4ick'
    MYSQL_PASSWORD = 'Kaban4ickJava'
    MYSQL_DB = 'kudryashka_bonus'

MOCK_phone = '79991234567'
MOCK_ADMIN_PHONE = '78991234567'

SECRET_KEY = os.urandom(32)

STATIC_VERIFICATION_CODE = "123456"