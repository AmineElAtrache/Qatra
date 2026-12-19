FROM qatra-prithvi:latest
WORKDIR /app
COPY requirements.txt .
# Development can reuse the supplied image without reinstalling its model stack.
RUN python -m pip install --no-cache-dir fastapi==0.115.6 'uvicorn[standard]==0.34.0' pydantic==2.10.4 earthengine-api==1.7.53 requests==2.32.3 shapely==2.2.0 pyproj==3.7.2
COPY app ./app
COPY config ./config
ENV PRITHVI_DATA_ROOT=/data PRITHVI_CONFIG=/app/config/prithvi_config.json PRITHVI_ANALYSIS_CONFIG=/app/config/analysis_config.json PRITHVI_DEVICE=cpu PRITHVI_CPU_THREADS=2 PRITHVI_ENABLE_DOCS=false PRITHVI_LOG_LEVEL=INFO PRITHVI_MAX_PENDING_JOBS=3 PRITHVI_JOB_SHUTDOWN_TIMEOUT_SECONDS=5 OMP_NUM_THREADS=2
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8090","--workers","1"]
