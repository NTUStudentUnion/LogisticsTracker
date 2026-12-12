# syntax=docker/dockerfile:1.7
#
# Frontend image. Build targets:
#   dev   Vite dev server with hot reload (source is bind-mounted; node_modules stay in the image)
#   prod  the built SPA served by Caddy (the default target). Caddy also reverse-proxies the API;
#         its configuration is mounted from deploy/Caddyfile by compose.prod.yaml.

ARG NODE_VERSION=24
ARG CADDY_VERSION=2

FROM node:${NODE_VERSION}-alpine AS deps
WORKDIR /app
COPY package.json yarn.lock ./
RUN --mount=type=cache,target=/usr/local/share/.cache/yarn \
    yarn install --frozen-lockfile --network-timeout 100000

# ---- dev --------------------------------------------------------------------------------------
FROM deps AS dev
COPY . .
EXPOSE 5173
CMD ["yarn", "dev", "--host", "0.0.0.0"]

# ---- build ------------------------------------------------------------------------------------
FROM deps AS build
COPY . .
# Type-checks first, then bundles into /app/dist.
RUN yarn build

# ---- prod -------------------------------------------------------------------------------------
FROM caddy:${CADDY_VERSION}-alpine AS prod
COPY --from=build /app/dist /srv
EXPOSE 80 443
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
