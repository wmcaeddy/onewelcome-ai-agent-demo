FROM python:3.12-slim
RUN pip install --no-cache-dir fastmcp==3.4.18
WORKDIR /app
COPY bank.py .
USER nobody
ENV HOME=/tmp
CMD ["python", "bank.py"]
