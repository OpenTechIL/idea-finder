ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
FROM ${PYTHON_IMAGE} AS build
WORKDIR /build
COPY pyproject.toml LICENSE ./
COPY src ./src
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --no-cache-dir --only-binary=:all: '.[production]' \
    && /opt/venv/bin/python -m pip check
RUN /opt/venv/bin/python -m pip uninstall --yes pip

FROM ${PYTHON_IMAGE} AS prepared
# Apply security updates published since the pinned base was built.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
RUN /usr/local/bin/python -m pip uninstall --yes pip \
    && rm -rf /usr/local/lib/python*/ensurepip \
    && groupadd --gid 10001 app && useradd --uid 10001 --gid 10001 --no-create-home app \
    && install -d -m 0750 -o app -g app /var/lib/idea-finder /backups
COPY --from=build /opt/venv /opt/venv

# Ship the patched filesystem without lower layers containing replaced packages or pip.
FROM scratch AS runtime
COPY --from=prepared / /
ENV PATH="/opt/venv/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin" \
    LANG=C.UTF-8 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    IDEA_FINDER_DB=/var/lib/idea-finder/ideas.sqlite3
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=20s \
    CMD ["python", "-m", "idea_finder.operations", "probe"]
CMD ["gunicorn", "--bind=0.0.0.0:8000", "--workers=1", "--threads=4", "--worker-tmp-dir=/tmp", "--config=python:idea_finder.gunicorn_config", "idea_finder.operations:production_app()"]
