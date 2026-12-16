# Keep the existing service and its mounts; do not install an unverified collector.
FROM swr.cn-north-4.myhuaweicloud.com/ddn-k8s/docker.io/library/python@sha256:1765150c232b7bd6492ac7dbea2ba2279a8ca1db5829354c2822bd833abfce6b

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    PIP_DEFAULT_TIMEOUT=120

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-noto-cjk iputils-ping \
    && rm -rf /var/lib/apt/lists/* \
    && pip3 install --no-cache-dir -r /app/requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

COPY . .

RUN mkdir -p output/reports output/logs output/blueprints

EXPOSE 8899

CMD ["python3", "entrypoint.py"]
