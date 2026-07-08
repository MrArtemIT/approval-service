# approval-service

Тестовое задание: сервис согласования контента. Принимает заявки на согласование
в рамках workspace и фиксирует итоговое решение (approve / reject / cancel).

Стек: Python 3.12, FastAPI, SQLAlchemy 2, Alembic. Локально работает на SQLite,
в docker-compose - PostgreSQL.

## Запуск в Docker

```bash
docker compose up --build
```

Поднимет PostgreSQL и сам сервис на http://localhost:8000, миграции применятся сами.
Swagger: http://localhost:8000/docs

## Запуск локально (SQLite)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload
```

База по умолчанию - `sqlite:///./approval.db`, можно переопределить через
переменную окружения `DATABASE_URL`.

## Тесты

```bash
pip install -r requirements-dev.txt
pytest
```

Тесты гоняются на отдельной SQLite-базе, схема накатывается теми же alembic-миграциями.

## Auth

Настоящей авторизации нет, по заданию достаточно заглушки. Каждый запрос к API
должен нести три заголовка:

- `X-User-Id` - кто делает запрос, например `usr_1`
- `X-Workspace-Id` - workspace, к которому выдан доступ, например `ws_1`
- `X-Actions` - список разрешённых действий через запятую

Действия: `approval:read` (чтение), `approval:create` (создание),
`approval:decide` (approve/reject), `approval:cancel` (cancel).

Нет заголовков - 401. Workspace в заголовке не совпадает с workspace из пути,
или нужного действия нет в списке - 403.

## Идемпотентность

POST на создание заявки требует заголовок `Idempotency-Key`. Повтор запроса с тем
же ключом и телом вернёт уже созданную заявку, дублей не будет. Тот же ключ с
другим телом - 409.

На approve/reject/cancel ключ опционален: с ним повтор вернёт сохранённый ответ,
без него повторное решение по уже закрытой заявке даст 409.

## API

```
GET  /health
GET  /ready
POST /api/v1/workspaces/{workspace_id}/approval-requests
GET  /api/v1/workspaces/{workspace_id}/approval-requests?status=&limit=&offset=
GET  /api/v1/workspaces/{workspace_id}/approval-requests/{request_id}
POST /api/v1/workspaces/{workspace_id}/approval-requests/{request_id}/approve
POST /api/v1/workspaces/{workspace_id}/approval-requests/{request_id}/reject
POST /api/v1/workspaces/{workspace_id}/approval-requests/{request_id}/cancel
```

Создание заявки:

```bash
curl -s -X POST http://localhost:8000/api/v1/workspaces/ws_1/approval-requests \
  -H 'Content-Type: application/json' \
  -H 'X-User-Id: usr_author' \
  -H 'X-Workspace-Id: ws_1' \
  -H 'X-Actions: approval:create' \
  -H 'Idempotency-Key: create-pub-123-v1' \
  -d '{
    "sourceType": "publication",
    "sourceId": "pub_123",
    "title": "Instagram reel draft",
    "description": "Needs final approval",
    "reviewerUserIds": ["usr_1", "usr_2"]
  }'
```

Согласование:

```bash
curl -s -X POST http://localhost:8000/api/v1/workspaces/ws_1/approval-requests/{request_id}/approve \
  -H 'Content-Type: application/json' \
  -H 'X-User-Id: usr_1' \
  -H 'X-Workspace-Id: ws_1' \
  -H 'X-Actions: approval:decide' \
  -d '{"comment": "Approved"}'
```

Отклонение - `POST .../reject` с телом `{"reason": "..."}` (действие `approval:decide`),
отмена - `POST .../cancel` с телом `{"reason": "..."}` (действие `approval:cancel`).

## Аудит и события

Каждое успешное изменение пишет запись в таблицу `audit_log` (кто, что, когда)
и событие в `outbox_events` - transactional outbox, чтобы потом прикрутить
публикацию в брокер. Подробнее в [DESIGN.md](DESIGN.md).
