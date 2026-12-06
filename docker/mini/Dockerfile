FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends git coreutils bash \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir pytest==8.3.5
WORKDIR /testbed
RUN git init -q && git config user.name 'Mini-SWE Fixture' \
    && git config user.email 'fixture@example.invalid' \
    && git commit --allow-empty -qm 'Empty reusable environment'
ENV PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
CMD ["sleep", "infinity"]
