FROM postgres:16-alpine
RUN apk add --no-cache age
COPY --chmod=755 l1-archive /usr/local/bin/l1-archive
