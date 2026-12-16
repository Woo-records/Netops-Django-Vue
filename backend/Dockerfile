FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential default-libmysqlclient-dev pkg-config iputils-ping curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn mysqlclient

COPY . .

EXPOSE 8000

# 迁移 + 初始化在容器启动时执行，init_data 是幂等的
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py init_data && gunicorn config.wsgi:application -c gunicorn.conf.py"]
