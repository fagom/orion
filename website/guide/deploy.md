# Deploy to a server

`deploy/` holds a complete single-server setup, used for the reference deployment on an Ubuntu EC2 instance next
to OpenAlgo.

| Piece | Details |
|---|---|
| **systemd** (`orion.service`) | One uvicorn worker on `127.0.0.1:8110`; the firm runner lives inside it. Memory-capped, sandboxed |
| **nginx** (`nginx-capital.conf`) | Reverse proxy with Let's Encrypt TLS (`certbot --nginx`) |
| **Postgres 18** in Docker | On `127.0.0.1:5433`, memory-capped (`server-db-setup.sh`), which also generates the database password and sign-in secret into `/etc/orion/orion.env` |
| **Sign-in** | First visit runs a one-time setup that creates the administrator; then sign in with email or username |

Passwords are scrypt-hashed, sessions live in httpOnly cookies (1-hour access token, renewed silently from a
30-day refresh token), failed attempts are rate-limited, and signing out revokes every session on every device.

## First install

```sh
export ORION_HOST=ubuntu@<server> ORION_SSH_KEY=<path/to/key.pem>
ssh -i $ORION_SSH_KEY $ORION_HOST 'sudo install -d -o $USER -m 755 /opt/orion'
deploy/deploy.sh --sync-only           # first copy of the code
ssh -i $ORION_SSH_KEY $ORION_HOST 'bash /opt/orion/deploy/server-setup.sh && bash /opt/orion/deploy/server-db-setup.sh'
# then add the OpenAlgo and Anthropic keys to /etc/orion/orion.env (see deploy/orion.env.example)
deploy/copy-data.sh                    # optional: copy local data to the server
```

## Every release

```sh
deploy/deploy.sh                       # build, sync, deps, migrations, restart
```

::: warning Secrets
Never commit the real `orion.env`. It lives only on the server (`root:orion`, mode 640).
:::
