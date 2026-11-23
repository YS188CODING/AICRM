FROM python:3.11-slim
WORKDIR /app
# 国内服务器直连 PyPI 很慢甚至超时，默认走清华源；可用 --build-arg 覆盖
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PIP_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn
COPY requirements.txt .
RUN pip install --no-cache-dir \
      -i "$PIP_INDEX_URL" --trusted-host "$PIP_TRUSTED_HOST" \
      -r requirements.txt
COPY app ./app
# 租户配置：不复制进镜像，容器里读不到 config/tenant.yaml，
# brand/阶段措辞/市场等会静默退回硬编码默认值（页面看着正常，实际是错的）
COPY config ./config
# 运维脚本（演示数据种子、目录构建）需要在容器内执行
COPY scripts ./scripts
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
