FROM python:3.11.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ --trusted-host mirrors.aliyun.com -r requirements.txt

COPY . .

EXPOSE 8765

CMD ["gunicorn", "-w", "4", "-b", "0.0.0.0:8765", "--timeout", "60", "app:app"]
