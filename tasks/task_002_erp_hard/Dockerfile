FROM python:3.11-slim

WORKDIR /app

RUN pip install --no-cache-dir flask==3.1.0

COPY app.py seed.py physical_audit.csv ./

RUN python3 seed.py

EXPOSE 5000

CMD ["python3", "app.py"]
