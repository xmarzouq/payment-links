This repository contains the payment-links API and a local provider simulator.

## client/README.md

Terminal 1: Docker Compose (Postgres, Redis, migrate, API) and a curl walkthrough for every endpoint — see [client/README.md](client/README.md).

## server/README.md

Terminal 2: provider simulator on `127.0.0.1:8001` and `/settle` scenarios — see [server/README.md](server/README.md).

Start the client stack first, then the server; Compose does not start the simulator.

Dev API key names and the webhook secret are documented in those READMEs, not here.
