.PHONY: install migrate seed run test build up down logs

install:
	cd backend && python -m pip install -r requirements.txt
	cd frontend && npm install

migrate:
	cd backend && python manage.py migrate

seed:
	cd backend && python manage.py init_data

run:
	cd backend && python manage.py runserver 0.0.0.0:8000

test:
	cd backend && python manage.py test tests -v 2

build:
	cd frontend && npm run build

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f backend
