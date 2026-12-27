FROM python:3.11-slim

WORKDIR /app

# 云端只做接口转发，页面继续放 GitHub Pages，镜像保持最小
COPY proxy.py /app/proxy.py

ENV PORT=80
ENV PYTHONUNBUFFERED=1

EXPOSE 80

CMD ["python", "proxy.py", "--host", "0.0.0.0"]
