FROM qatra-prithvi-model:latest
WORKDIR /app
COPY requirements.txt .
COPY cpu-constraints.txt /tmp/cpu-constraints.txt
RUN python -m pip install --no-cache-dir -c /tmp/cpu-constraints.txt -r requirements.txt \
    && python -m pip check \
    && python -c "import torch, torchvision; assert torch.__version__ == '2.16.0+cpu'; assert torchvision.__version__ == '0.29.2+cpu'; assert torch.version.cuda is None; assert not torch.cuda.is_available(); print('verified CPU torch/torchvision', torch.__version__, torchvision.__version__)"
COPY app ./app
COPY config ./config
ENV PRITHVI_DATA_ROOT=/data PRITHVI_MODEL_CONFIG=/app/config/prithvi_config.json PRITHVI_ANALYSIS_CONFIG=/app/config/analysis_config.json PRITHVI_DEVICE=cpu PRITHVI_CPU_THREADS=2 PRITHVI_ENABLE_DOCS=false PRITHVI_LOG_LEVEL=INFO PRITHVI_MAX_PENDING_JOBS=3 PRITHVI_JOB_SHUTDOWN_TIMEOUT_SECONDS=5 OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8090","--workers","1"]
