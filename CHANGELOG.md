# Changelog

## [0.2.0](https://github.com/vtinev/pricewatch/compare/v0.1.2...v0.2.0) (2026-12-08)


### ⚠ BREAKING CHANGES

* the Docker image is now ghcr.io/vtinev/dropkeep, the CLI command is dropkeep, the Python package is dropkeep and the MCP script is mcp/dropkeep_mcp.py. Existing installs keep working: PW_* settings are unchanged, an existing pricewatch.db is still used, old PRICEWATCH_* MCP variables are still read and saved browser settings move to the new key names.

### Features

* rename PriceWatch to Dropkeep ([c4ca6d2](https://github.com/vtinev/pricewatch/commit/c4ca6d2cc87f822f0cac2f482578740bee490d36))

## [0.1.2](https://github.com/vtinev/pricewatch/compare/v0.1.1...v0.1.2) (2026-12-04)


### Bug Fixes

* keep page header buttons on one line ([9b22a97](https://github.com/vtinev/pricewatch/commit/9b22a9756de31910370acff6c5d00a7d54a136b0))

## [0.1.1](https://github.com/vtinev/pricewatch/compare/v0.1.0...v0.1.1) (2026-12-03)


### Continuous Integration

* automate versions, releases and image publishing ([d2064a8](https://github.com/vtinev/pricewatch/commit/d2064a814f0eaafaa991e12125d3ce4757423dc0))

## [0.1.0] - 2026-12-01

### Added

- Federated shopping and property searches, scheduled watches, price history and deal alerts.
- Optional Telegram, Web Push and local model integrations.
- Portable source packs, regional preferences and one-time pairing for single-user installations.
- A first-run setup wizard for region, currency, stores and alerts.
- A selectable currency for prices, filters, watch targets and alert messages.
