# The server as an image, for the clients and directories that start MCP servers in containers: Glama's
# listing (glama.ai/mcp/servers/dbelokursky/pg-explorer-mcp) builds this file from the default branch and
# starts the container to list the tools.
#
# The container speaks MCP on its stdin and stdout, as `pg-explorer-mcp` does: nothing listens on a port,
# and the client starts it with `docker run -i` and the PG* variables of its own (README, "Docker image").
# There is no HEALTHCHECK on purpose: a stdio server has nothing a probe could ask, and a check that never
# passes keeps a host waiting for "healthy" forever.
#
# Python 3.13: between the floor of 3.11 (pyproject.toml) and the newest line CI tests, 3.14. The tag follows
# the 3.13 patch releases; python:3.13-slim is published for linux/amd64 and linux/arm64 alike, so the same
# Dockerfile builds on both.

FROM python:3.13-slim AS build

# The checkout's wheel installed into a venv of its own. pg8000 is vendored and pure Python, so nothing is
# compiled; the only network access of the build is pip fetching the build backend, uv_build, into the isolated
# environment PEP 517 asks for. --no-deps: the package has none, and the lock is uv's, not pip's.
COPY . /src
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --no-deps --disable-pip-version-check /src

FROM python:3.13-slim

LABEL org.opencontainers.image.title="pg-explorer-mcp" \
    org.opencontainers.image.description="Read-only PostgreSQL MCP server over stdio, with no runtime dependencies" \
    org.opencontainers.image.source="https://github.com/dbelokursky/pg-explorer-mcp" \
    org.opencontainers.image.licenses="MIT"

COPY --from=build /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Not root, with a home of its own: the server reads ~/.pg-explorer-mcp and ~/.pgpass, and writes nothing
# unless PG_EXPLORER_MCP_QUERY_LOG names a file.
RUN useradd --create-home --uid 1000 --shell /usr/sbin/nologin mcp
USER mcp
WORKDIR /home/mcp

CMD ["pg-explorer-mcp"]
