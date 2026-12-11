# Локальные секреты приложения. Файл в .gitignore - не коммитить!
SQL = dict(
    server='192.168.100.212',
    user='sa',
    password='SpwR!12356',
    database='spwr_factory',
    login_timeout=15,
    timeout=120,
)
# Токен МойСклада можно держать файлом или вписать сюда напрямую
MS_TOKEN_FILE = 'zk/skills/moysklad/token.txt'

MS_TOKEN = ""  # если непусто - используется вместо файла
