# Installing PriceWatch

This guide is for anyone, including people who rarely use a terminal. You need about
ten minutes. PriceWatch runs on your own computer and keeps all its data there.

## 1. Install Docker

PriceWatch runs inside Docker, which packages everything it needs.

- Windows and macOS: install [Docker Desktop](https://www.docker.com/products/docker-desktop/)
  and start it. Wait until it says Docker is running.
- Linux: install [Docker Engine](https://docs.docker.com/engine/install/) with the
  Compose plugin.

## 2. Download one file

1. Create a folder for PriceWatch, for example `PriceWatch` in your home folder.
2. Open this address in your browser:
   <https://raw.githubusercontent.com/vtinev/pricewatch/main/compose.release.yaml>
3. Save the page into that folder as `compose.yaml`. The name matters: Docker looks for
   that name.

## 3. Start PriceWatch

Open a terminal in that folder. On Windows: open the folder in File Explorer, click
the address bar, type `powershell` and press Enter. On macOS: right-click the folder
in Finder, choose Services, then New Terminal at Folder.

Run:

```sh
docker compose up -d
```

The first start downloads PriceWatch, which can take a few minutes.

## 4. Open it and pair your browser

Show the startup messages:

```sh
docker compose logs pricewatch
```

Look for this block:

```
============================================================
PriceWatch is ready.
Open:          http://127.0.0.1:18010
Pairing code:  ...
The code works once and expires in 10 minutes.
============================================================
```

Open the address in your browser and enter the pairing code. On a new installation a
short setup wizard follows: it asks for your language, timezone and currency, offers
a first set of stores, and lets you connect Telegram. Every step can be skipped and
changed later, and **Settings > Run setup again** reopens it. If the code expired,
make a new one:

```sh
docker compose exec pricewatch pricewatch pair
```

The home page then shows three getting-started steps: set your region, add stores,
and track something. To add your own store, continue with
[Your first store](FIRST_STORE.md).

## Everyday tasks

Run these in the same folder.

Stop PriceWatch (your data is kept):

```sh
docker compose stop
```

Start it again:

```sh
docker compose start
```

Update to the latest version:

```sh
docker compose pull
docker compose up -d
```

Make a backup: open Settings and choose Backup. Backups stay inside PriceWatch's
storage; to copy them into the current folder, run:

```sh
docker compose cp pricewatch:/app/data/backups ./pricewatch-backups
```

See [Backup and restore](BACKUP_RESTORE.md) for restoring.

## Changing settings

Create a file named `.env` in the same folder, add a line per setting, then run
`docker compose up -d` again. For example, to use another port:

```sh
PW_HOST_PORT=8080
```

The Telegram bot token, the alert times and the local AI model can also be set from
the Settings page instead. All options are listed in the README.

PriceWatch only accepts connections from this computer by default. To open it from
your phone on the same home network, add `PW_BIND=0.0.0.0`. Do this only on a network
you trust, and never expose PriceWatch directly to the internet.

## Uninstalling

Remove PriceWatch but keep its data, so you can install it again later:

```sh
docker compose down
```

Remove PriceWatch and delete all its data, including watches and price history:

```sh
docker compose down -v
```
