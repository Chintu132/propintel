# Spark and Delta for the lakehouse only. The web app has its own image and never installs these.
FROM python:3.11-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 SPARK_LOCAL_IP=127.0.0.1
WORKDIR /work
COPY lakehouse/requirements.txt ./lakehouse/requirements.txt
RUN pip install --no-cache-dir -r lakehouse/requirements.txt
# Fetch the Delta jars once, at build time, so a run needs no network.
RUN python -c "from delta import configure_spark_with_delta_pip as d; from pyspark.sql import SparkSession as S; d(S.builder.master('local[1]')).getOrCreate().stop()"
