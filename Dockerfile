# Build from repository source; no prebuilt server/webapp or local binaries required.
FROM --platform=$BUILDPLATFORM node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS webapp
WORKDIR /src/client
COPY client/package.json client/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY client/ ./
ARG SOURCE_DATE_EPOCH=0
RUN npm run build && test -s /src/server/webapp/index.html && \
    node -e 'const fs = require("fs"); const p = "/src/server/webapp/ngsw.json"; \
      const manifest = JSON.parse(fs.readFileSync(p, "utf8")); \
      const epoch = Number(process.env.SOURCE_DATE_EPOCH); \
      if (!Number.isSafeInteger(epoch) || epoch < 0) throw new Error("Invalid SOURCE_DATE_EPOCH"); \
      manifest.timestamp = epoch * 1000; fs.writeFileSync(p, JSON.stringify(manifest, null, 2));'

FROM --platform=$BUILDPLATFORM golang:1.26.11-alpine@sha256:ae52b5bc6ed045a9ed26ab03dc19327a802a9cc9aa8b27ed57f5c6b60579b0bb AS build
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
WORKDIR /src/server
COPY server/go.mod server/go.sum ./
RUN go mod download && go mod verify
COPY server/ ./
COPY --from=webapp /src/server/webapp/ ./webapp/
ARG TARGETOS
ARG TARGETARCH
RUN test "$TARGETOS/$TARGETARCH" = linux/amd64 && \
    go test -mod=readonly ./... && \
    GOOS=$TARGETOS GOARCH=$TARGETARCH go build -mod=readonly -trimpath -buildvcs=false \
      -ldflags="-s -w -buildid=" -o /out/rdio-scanner . && \
    GOOS=$TARGETOS GOARCH=$TARGETARCH go test -mod=readonly -c -o /out/rdio-scanner.test .

FROM alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2 AS runtime
# Direct package versions are pinned; Alpine's transitive package repository can evolve.
RUN apk add --no-cache ca-certificates=20261020-r0 ffmpeg=8.0.1-r1 \
      mailcap=2.1.54-r0 tzdata=2026f-r0 && mkdir -p /app/data
WORKDIR /app
ENV DOCKER=1
COPY --from=build /out/rdio-scanner ./rdio-scanner
# Run the compiled tests on the target CPU with the actual runtime ffmpeg.
# The test binary is mounted for this layer only and is absent from the image.
RUN --mount=type=bind,from=build,source=/out/rdio-scanner.test,target=/tmp/rdio-scanner.test \
    RDIO_REQUIRE_FFMPEG=1 /tmp/rdio-scanner.test -test.v
COPY LICENSE /usr/share/licenses/rdio-scanner/LICENSE
VOLUME ["/app/data"]
EXPOSE 3000
ENTRYPOINT ["./rdio-scanner", "-base_dir", "/app/data"]
