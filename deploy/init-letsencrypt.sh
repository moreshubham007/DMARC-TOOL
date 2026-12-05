#!/bin/sh
# One-time: get the first Let's Encrypt certificate. Afterwards the certbot service renews
# it and Nginx reloads it on its own. Run from the repository root on the server:
#   sh deploy/init-letsencrypt.sh            # real certificate
#   sh deploy/init-letsencrypt.sh --staging  # test run (untrusted cert, no rate limits)
# Needs APP_DOMAIN and LETSENCRYPT_EMAIL in .env.production, and the domain's DNS A/AAAA
# records pointing at this server with ports 80 and 443 open.
set -eu

ENV_FILE=.env.production
COMPOSE="docker compose -f docker-compose.prod.yml --env-file $ENV_FILE"
value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1; }
DOMAIN=$(value APP_DOMAIN)
EMAIL=$(value LETSENCRYPT_EMAIL)
[ -n "$DOMAIN" ] && [ -n "$EMAIL" ] || { echo "Set APP_DOMAIN and LETSENCRYPT_EMAIL in $ENV_FILE" >&2; exit 1; }
STAGING=""
[ "${1:-}" = "--staging" ] && STAGING="--staging"
LIVE=/etc/letsencrypt/live/$DOMAIN

if $COMPOSE run --rm --entrypoint sh certbot -c "test -f $LIVE/fullchain.pem && test ! -f $LIVE/README.dummy"; then
  echo "A certificate for $DOMAIN already exists; the certbot service renews it."
  exit 0
fi

echo "Creating a temporary self-signed certificate so Nginx can start..."
$COMPOSE run --rm --entrypoint sh certbot -c "mkdir -p $LIVE && \
  openssl req -x509 -nodes -newkey rsa:2048 -days 1 -subj /CN=localhost \
    -keyout $LIVE/privkey.pem -out $LIVE/fullchain.pem && echo dummy > $LIVE/README.dummy"

echo "Starting Nginx..."
$COMPOSE up -d nginx

echo "Requesting the Let's Encrypt certificate for $DOMAIN..."
$COMPOSE run --rm --entrypoint sh certbot -c "rm -rf $LIVE /etc/letsencrypt/archive/$DOMAIN /etc/letsencrypt/renewal/$DOMAIN.conf"
$COMPOSE run --rm --entrypoint certbot certbot certonly --webroot -w /var/www/certbot \
  $STAGING -d "$DOMAIN" --email "$EMAIL" --agree-tos --no-eff-email --rsa-key-size 4096

$COMPOSE exec nginx nginx -s reload
echo "Done: https://$DOMAIN"
