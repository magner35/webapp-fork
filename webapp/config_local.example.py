# Локальные секреты приложения. Скопируй в config_local.py (он в .gitignore!)
SQL = dict(
    server="192.168.100.212",
    user="sa",
    password="УКАЖИ_ПАРОЛЬ",
    database="spwr_factory",
    login_timeout=15,
    timeout=120,
)
# Токен МойСклада можно держать файлом или вписать сюда напрямую
MS_TOKEN_FILE = "zk/skills/moysklad/token.txt"

MS_TOKEN = ""  # если непусто — используется вместо файла
