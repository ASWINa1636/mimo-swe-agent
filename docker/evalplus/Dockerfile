FROM mimo-mini-swe:pilot-v1

ENV XDG_CACHE_HOME=/opt/evalplus-cache \
    PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    EVALPLUS_MAX_MEMORY_BYTES=1610612736

# Install compatible dependencies
RUN pip install --no-cache-dir \
    'evalplus==0.3.1' \
    'numpy==1.26.4' \
    'pyarrow==20.0.0' \
    'datasets==3.6.0' \
    'transformers<5' \
    && pip check

COPY worker.py /opt/evalplus-worker.py

# Download and validate benchmark datasets
RUN python -c "from evalplus.data import get_human_eval_plus,get_mbpp_plus; from evalplus.eval import untrusted_check; from evalplus.gen.util import trusted_exec; assert len(get_human_eval_plus())==164; assert len(get_mbpp_plus())==378" \
    && chmod -R a+rX /opt/evalplus-cache

WORKDIR /tmp

USER 10001:10001

ENTRYPOINT ["python", "/opt/evalplus-worker.py"]