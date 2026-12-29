# Horizon's own image plus Pillow, which local/pictures.py needs to shrink pictures.
# run.sh builds it when it is missing or out of date.
ARG HORIZON=horizon-horizon
FROM ${HORIZON}
RUN uv pip install --no-cache pillow==13.0.0
