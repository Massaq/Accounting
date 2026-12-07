# Програмна система «Особиста бухгалтерія» (Курсовий проєкт, ТРПЗ)

Виконавець: студент гр. ІА-42 Гнітій Максим Олександрович.

## Стек технологій (відповідає Розділу 1)
- **Backend / API:** Python 3.12, Flask 3.x, **flask-smorest**, **marshmallow**, **Flask-JWT-Extended**, Gunicorn
- **База даних:** PostgreSQL 16, **SQLAlchemy 2.x ORM**, драйвер **psycopg 3**, міграції **Alembic**
- **Фонові задачі та OCR:** RabbitMQ, Celery Worker, Celery Beat, Tesseract OCR (`pytesseract`, `Pillow`), `pypdf`
- **Фронтенд та експорт:** Jinja2 (світла тема), Chart.js (кільцева, кругова, стовпчикова, лінійна), `openpyxl` (`.xlsx`)
- **Інфраструктура:** Docker, Docker Compose (7 сервісів із контейнером міграцій `migrate`), Nginx із TLS 1.2/1.3, GitHub Actions CI

## 1. Запуск у Docker
```bash
docker compose down -v
docker compose up --build
```
Перевірка міграції Alembic:
```bash
docker compose logs migrate
```
Адреси після запуску:
- **HTTP:** http://localhost:8080
- **HTTPS (TLS 1.2/1.3):** https://localhost:8443
- **Swagger UI (автогенерація flask-smorest / OpenAPI 3.0.3):** http://localhost:8080/api/docs
- **RabbitMQ Management:** http://localhost:15672 (`guest` / `guest`)

Демо-акаунти:
- Адміністратор сім'ї: `m.hnitii` / `StrongPass123`
- Член сім'ї: `o.hnitii` / `MemberPass456`

## 2. Запуск тестів усередині контейнера (або у `.venv`)
```bash
docker compose exec gateway pytest --cov=services --cov=shared --cov=gateway -v
```
