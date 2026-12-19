# Changelog

## [0.5.0](https://github.com/vtinev/dropkeep/compare/v0.4.2...v0.5.0) (2026-12-19)


### Features

* **adapters:** add Praktiker and IKEA Bulgaria full-catalog adapters ([a82fe03](https://github.com/vtinev/dropkeep/commit/a82fe03b8dec9602cf5f7e7969175b18bd15ce01))


### Bug Fixes

* **facebook:** search goods through the Marketplace search path ([f28b9d4](https://github.com/vtinev/dropkeep/commit/f28b9d44690f76550fb1607e08b1354f1ee1d5f5))
* **fetcher:** fall back to plain HTTP when the configured tier is not installed ([d6ad135](https://github.com/vtinev/dropkeep/commit/d6ad1354301d1abb0a420974c5d296d90896ae99))

## [0.4.2](https://github.com/vtinev/dropkeep/compare/v0.4.1...v0.4.2) (2026-12-09)


### Bug Fixes

* **pwa:** version the logo and icon URLs so phones drop the old logo ([eb26236](https://github.com/vtinev/dropkeep/commit/eb26236b8943fb0946484167ce06b4f250dc6c8a))

## [0.4.1](https://github.com/vtinev/dropkeep/compare/v0.4.0...v0.4.1) (2026-12-08)


### Bug Fixes

* **ui:** keep shopping lists, search and property inside a phone screen ([9521649](https://github.com/vtinev/dropkeep/commit/95216496cc2fa2332e5b3df1b4c3512e0ef9190d))
* **ui:** tighten the digit groups in large numbers ([5d9bf1c](https://github.com/vtinev/dropkeep/commit/5d9bf1cf8933c704cb88cef66c3e8f74068b2a91))

## [0.4.0](https://github.com/vtinev/dropkeep/compare/v0.3.0...v0.4.0) (2026-12-08)


### ⚠ BREAKING CHANGES

* Dropkeep is now licensed under AGPL-3.0-only. Releases up to and including 0.3.0 remain available under the MIT License.

### Miscellaneous Chores

* relicense Dropkeep under AGPL-3.0 ([d1c79fa](https://github.com/vtinev/dropkeep/commit/d1c79fa3d06a67d02d0dae0960e130529e727253))

## [0.3.0](https://github.com/vtinev/dropkeep/compare/v0.2.0...v0.3.0) (2026-12-08)


### Features

* **listings:** show when second-hand ads were published ([cc3e0af](https://github.com/vtinev/dropkeep/commit/cc3e0af14368286d0cd94414d4905dd9ba8cc40c))
* **mcp:** create, test and edit sources ([327474e](https://github.com/vtinev/dropkeep/commit/327474e25c0862a2f725f249f397eed3fd1e9232))
* **packs:** add source packs from a link and refresh them ([913fa03](https://github.com/vtinev/dropkeep/commit/913fa0345a0b24c83de8f342b9217a3c2c9958f4))
* **search:** choose stores and filter results on Search and Property ([38a151c](https://github.com/vtinev/dropkeep/commit/38a151c9e2b3e9333bbd2a610b21c22b876f42a8))
* **settings:** edit store keys, AI connections and scraping limits in the app ([4eca2aa](https://github.com/vtinev/dropkeep/commit/4eca2aa69b90179ff4c5659bf7f72d60c03b1111))
* **sources:** sources declare the keys and options they need ([211268b](https://github.com/vtinev/dropkeep/commit/211268bfabcf4f159ed2dba575573f524c002e8d))
* **ui:** add packs in a dialog, collapse installed packs ([1ce668d](https://github.com/vtinev/dropkeep/commit/1ce668df644a67c5694b33d6282a52e4871dfe00))
* **ui:** clearer alerts, amber analytics, Ctrl+P and text list items ([6cbe575](https://github.com/vtinev/dropkeep/commit/6cbe575cfe34e7ff6c5192114c8b45424f627ff6))
* **ui:** Console theme, grouped navigation and a home overview ([a44eb02](https://github.com/vtinev/dropkeep/commit/a44eb02f08ee97f86c5308cd7270c1e0097be383))
* **ui:** new Dropkeep logo in graphite and amber ([a8240c2](https://github.com/vtinev/dropkeep/commit/a8240c27c2b7c0965dfea7d431d633422a7adf17))
* **ui:** rows for property listings, grouped settings, ranked analytics deals ([436bc17](https://github.com/vtinev/dropkeep/commit/436bc1759d10b69f15f005137da4a12677c72b7f))
* **ui:** table layouts for watches, deals, alerts and sources ([2e05d27](https://github.com/vtinev/dropkeep/commit/2e05d274f7b71fe049e061fdc645b516c5ff336c))


### Bug Fixes

* **ebay:** report a failed search instead of an empty one ([8c82fa7](https://github.com/vtinev/dropkeep/commit/8c82fa7a19af8e2b126ec68558c3dbf0f46fa362))
* **health:** an empty degraded run is a failure, not a recovery ([6302d83](https://github.com/vtinev/dropkeep/commit/6302d83d03d714309aa75321411fc658d7df50d5))
* **ozone:** search through the storefront's public index ([f177ac9](https://github.com/vtinev/dropkeep/commit/f177ac96729f8c53f5eb0209d1b5655c5261b38c))
* **pazaruvaj:** fetch with the Safari browser profile ([cc3fd4d](https://github.com/vtinev/dropkeep/commit/cc3fd4dd51e7916e4396c20bdca20078139360c5))
* **pazaruvaj:** report a failed search instead of an empty one ([714710c](https://github.com/vtinev/dropkeep/commit/714710ca88f75cf8663346c168a6e07d755d79c0))
* **pwa:** refresh the offline cache when a public file changes ([9cdeb45](https://github.com/vtinev/dropkeep/commit/9cdeb452cf8853facc1de7ccbedbf89c20a10ec5))
* **pwa:** stop CDNs and browsers holding old logos and icons ([ba58f1e](https://github.com/vtinev/dropkeep/commit/ba58f1e620e2f754e400cf42c70b887f7f5a1480))
* **sources:** honest failures for retailers, no false alarm for BILLA ([dfae03f](https://github.com/vtinev/dropkeep/commit/dfae03f71f1f4b6cbfd203d02f60aee7b1cb2a5d))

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
