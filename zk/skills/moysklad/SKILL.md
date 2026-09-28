---
name: moysklad
description: Доступ к API МойСклада (учётная система). Использовать, когда пользователь просит поработать с МойСкладом: остатки, товары, заказы, контрагенты, документы, отчёты, синхронизация данных.
---

# Работа с API МойСклада

Доступ настроен и проверен. Токен лежит рядом с этим файлом: `token.txt`.

## Важно: схема авторизации

Этот аккаунт МойСклада принимает токен **только как Bearer**, а не как Basic:

```bash
TOKEN=$(cat "$(dirname "$SKILL_FILE")/token.txt")   # или прочитать файл напрямую
curl -s --compressed -H "Authorization: Bearer $TOKEN" \
  "https://api.moysklad.ru/api/remap/1.2/entity/product?limit=5"
```

Basic-вариант (`-u TOKEN:`) и токен в пароле возвращают ошибку 1056 «Неправильный пароль или ключ авторизации» — это особенность аккаунта, токен при этом рабочий.

## Базовые факты

- Базовый URL: `https://api.moysklad.ru/api/remap/1.2`
- ВАЖНО (с 09.2026): nginx МойСклад отдаёт пустой 415 на ЛЮБОЙ запрос без `Accept-Encoding: gzip` (curl: флаг `--compressed`; .NET HttpClient: AcceptEncoding.ParseAdd("gzip") + AutomaticDecompression). И .NET HttpClient ломает строгий заголовок Accept — `application/json;charset=utf-8` нормализуется с пробелом → 400 error 1062; из PowerShell/.NET использовать curl.exe с точным заголовком. `online.moysklad.ru` для remap/1.2 выключен (410 code 1998).
- Аккаунт: Пикуль И. В. (`i_pikul@spwrby`)
- Ошибки приходят в JSON: `{"errors":[{"error":..., "code":..., "moreInfo":...}]}`
- Пагинация: `limit` (макс. 100) + `offset`; в ответе есть `meta.nextHref`
- Справка по API: https://dev.moysklad.ru/doc/api/remap/1.2/

## Частые эндпоинты

| Что | URL |
|---|---|
| Товары | `/entity/product` |
| Остатки по складам | `/report/stock/all` |
| Заказы покупателей | `/entity/customerorder` |
| Контрагенты | `/entity/counterparty` |
| Сотрудники | `/entity/employee` |
| Склады | `/entity/store` |
| Отгрузки | `/entity/demand` |
| Приходные ордера | `/entity/supply` |

## Если токен перестал работать (ошибка 1056)

1. Проверить, что используется именно `Authorization: Bearer`.
2. Токен мог быть отозван — пользователь создаёт новый в веб-интерфейсе: Настройки → Интеграции → Токены → кнопка «Токен». Значение показывается один раз.
3. Обновить `token.txt` и проверить: `curl -s -H "Authorization: Bearer $TOKEN" .../context/employee`.

## Безопасность

Токен — полный доступ к аккаунту. Не выводить его целиком в лишних местах, не отправлять на внешние сервисы. Пользователь может отозвать его в любой момент в разделе Токены.
