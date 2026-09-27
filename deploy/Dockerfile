# MKEO 平台容器镜像：零依赖 Python（纯标准库），无需构建依赖。
# 把整个仓库 COPY 进去，data/ 建议用卷挂载持久化。
#
# 构建（在仓库根目录执行）：
#   docker build -f deploy/Dockerfile -t mkeo:latest .
FROM python:3.13-alpine

WORKDIR /app

# 平台引擎 + 界面 + 全部配置登记表（sites/ markets/ channels/ jobs/ data/，data 建议挂卷）
COPY . /app/mkeo

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai

EXPOSE 8787

# 安全约束：--host 0.0.0.0 时平台强制要求登录，没设口令会拒绝启动。
# 第一次启动前先设口令（容器里没有终端，用 --password 直接给）：
#   docker compose -f deploy/docker-compose.example.yml run --rm mkeo \
#     python mkeo/engine/gp.py passwd --password '你的口令'
CMD ["python", "mkeo/engine/gp.py", "serve", "--host", "0.0.0.0", "--port", "8787", "--no-open"]
