# The shared proxy, on a host with the campus route (README section 2): Caddy with
# Cloudflare's DNS module, so it can prove a campus hostname's certificate through
# DNS, since the host cannot be reached from the internet for the usual challenge.
# Built here rather than pulled from a stranger's image. The binary goes in without
# caddy:2's file capability: the proxy binds no port under 1024 inside, and with
# every capability dropped a file capability makes the kernel refuse to run it.
FROM caddy:2-builder AS builder
RUN xcaddy build --with github.com/caddy-dns/cloudflare

FROM caddy:2
COPY --from=builder /usr/bin/caddy /usr/bin/caddy
RUN caddy list-modules | grep -q '^dns.providers.cloudflare$'
