# syntax=docker/dockerfile:1.7
#
# Frontend image for DEVELOPMENT: the Vite dev server with hot reload (the source is bind-mounted;
# node_modules stay in the image). Production serves the built app from Django, in the image built from
# deploy/gcp/Dockerfile (Cloud Run).

ARG NODE_VERSION=24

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
