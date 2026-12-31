FROM node:24-alpine AS portal

WORKDIR /portal
COPY package.json package-lock.json .npmrc ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM caddy:2.11.9-builder-alpine AS caddy

# The Route 53 plugin proves to Let's Encrypt who owns the admin host name.
ENV XCADDY_SETCAP=1
RUN xcaddy build v2.11.9 --with github.com/caddy-dns/route53@v1.6.3

FROM caddy:2.11.9-alpine

COPY --from=caddy /usr/bin/caddy /usr/bin/caddy
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=portal /portal/dist /srv

# Don't run as root. Named volumes take over the owner of these folders.
RUN adduser -D -u 1000 caddy \
 && mkdir -p /data/caddy /config/caddy \
 && chown -R caddy:caddy /data /config
USER caddy

EXPOSE 8080
