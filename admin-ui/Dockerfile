FROM node:22-bookworm-slim AS build
WORKDIR /admin
COPY package*.json ./
COPY scripts/check-node-version.cjs scripts/clean-dist.mjs ./scripts/
RUN npm ci
COPY index.html tsconfig*.json vite.config.ts ./
COPY src/ ./src/
RUN npm run build

FROM scratch
COPY --from=build /admin/dist/ /
