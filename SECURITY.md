# Security

PriceWatch is designed for a single trusted user. The default Compose port binds to
localhost. Use a trusted network or an authenticated reverse proxy for remote access;
do not expose the application directly as a public multi-user service.

All configuration and data APIs require a bearer token. First-run pairing exchanges
a random, one-time code that expires after ten minutes. Keep tokens and startup
pairing codes private. Generate a fresh pairing code with `pricewatch pair`.

Shared source packs are data, not plugins. Imported HTML/JSON rules cannot execute
code, install dependencies, send arbitrary credentials, or access private network
addresses. Bundled Python adapters are trusted application code and can have
additional capabilities; review changes to those as code.

If you find a vulnerability, use the repository's private vulnerability reporting
feature if available. Otherwise contact the maintainer privately using their GitHub
profile before posting reproduction details. Do not publish credentials or exploit
information in public issues. Include the affected version and a minimal reproduction.
