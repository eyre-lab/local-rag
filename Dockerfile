FROM python:3.13-slim
WORKDIR /workspace
COPY . /workspace
RUN pip install --no-cache-dir .
ENV RAG_HOME=/workspace
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.webapi:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
