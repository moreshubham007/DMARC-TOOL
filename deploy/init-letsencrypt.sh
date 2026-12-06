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
# tr: an env file saved with Windows line endings would put CR characters into values.
value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | tr -d '\r'; }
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

dummy_cert() {
  echo "Creating a temporary self-signed certificate so Nginx can start..."
  $COMPOSE run --rm --entrypoint sh certbot -c "rm -rf $LIVE && mkdir -p $LIVE && \
    openssl req -x509 -nodes -newkey rsa:2048 -days 1 -subj /CN=localhost \
      -keyout $LIVE/privkey.pem -out $LIVE/fullchain.pem && echo dummy > $LIVE/README.dummy"
}
dummy_cert

# Recreate, not just "up": a crash-looping Nginx would otherwise wait out Docker's restart
# back-off and still be down when Let's Encrypt checks port 80.
echo "Starting Nginx..."
$COMPOSE up -d --force-recreate nginx
for _ in 1 2 3 4 5 6 7 8 9 10; do
  $COMPOSE exec -T nginx true 2>/dev/null && break
  sleep 3
done
$COMPOSE exec -T nginx true || { echo "Nginx did not start; see: $COMPOSE logs nginx" >&2; exit 1; }

echo "Requesting the Let's Encrypt certificate for $DOMAIN..."
$COMPOSE run --rm --entrypoint sh certbot -c "rm -rf $LIVE /etc/letsencrypt/archive/$DOMAIN /etc/letsencrypt/renewal/$DOMAIN.conf"
if ! $COMPOSE run --rm --entrypoint certbot certbot certonly --webroot -w /var/www/certbot \
  $STAGING -d "$DOMAIN" --email "$EMAIL" --agree-tos --no-eff-email --rsa-key-size 4096; then
  # Put the temporary certificate back so Nginx keeps running while you fix the cause.
  dummy_cert
  $COMPOSE restart nginx
  echo "Let's Encrypt failed (see above). Nginx is running with a temporary certificate." >&2
  echo "Check from outside: curl -sI http://$DOMAIN/.well-known/acme-challenge/test  (expect 404 from nginx)" >&2
  exit 1
fi

$COMPOSE exec nginx nginx -s reload
echo "Done: https://$DOMAIN"
