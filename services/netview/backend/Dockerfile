FROM python:3.11-slim

# 国内镜像加速构建（如不需要可删除这两行）
RUN pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple

WORKDIR /app

# 先装依赖（利用 docker 缓存层）
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# 拷贝后端与前端代码
COPY backend/ /app/backend/
COPY frontend/ /app/frontend/

ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1

EXPOSE 8000

# 用 uvicorn 启动 backend.main:app
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
