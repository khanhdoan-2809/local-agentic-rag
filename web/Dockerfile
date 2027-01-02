# Two images: the chat page (--target chat) and the admin portal (--target admin).

FROM node:24-alpine AS packages

WORKDIR /web
COPY package.json package-lock.json .npmrc ./
RUN npm ci --no-audit --no-fund
COPY . .

FROM packages AS chat-files
RUN npm run build:chat

FROM packages AS admin-files
RUN npm run build:admin

FROM caddy:2.11.9-builder-alpine AS caddy-route53

# The Route 53 plugin proves to Let's Encrypt who owns the admin host name.
ENV XCADDY_SETCAP=1
RUN xcaddy build v2.11.9 --with github.com/caddy-dns/route53@v1.6.3

FROM caddy:2.11.9-alpine AS server

COPY shared/site.caddy /etc/caddy/site.caddy

# Don't run as root. Named volumes take over the owner of these folders.
RUN adduser -D -u 1000 caddy \
 && mkdir -p /data/caddy /config/caddy \
 && chown -R caddy:caddy /data /config
USER caddy

EXPOSE 8080

FROM server AS chat
COPY chat/Caddyfile /etc/caddy/Caddyfile
COPY --from=chat-files /web/chat/dist /srv

FROM server AS admin
COPY --from=caddy-route53 /usr/bin/caddy /usr/bin/caddy
COPY admin/Caddyfile /etc/caddy/Caddyfile
COPY --from=admin-files /web/admin/dist /srv
