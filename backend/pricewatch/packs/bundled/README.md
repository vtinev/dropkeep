# Bundled source packs

Files in this folder are offered on the Sources page of every installation. None of
them is installed automatically; people choose what to install.

To propose a new pack or a fix:

1. Build and test the pack in your own installation (Sources → Add a source → Preview
   products), then export it.
2. Add the file here as `<pack-id>.json`. Keep pack and store IDs stable when fixing
   rules, so existing installations update instead of duplicating stores.
3. Add saved example pages under `backend/tests/fixtures/` and a parser test, so CI can
   check the rules without contacting the store. Remove personal data from those pages.
4. In the pull request, say when you last checked the rules against the live site and
   under which license you share them.

The full rules are under "Contributing a pack" in
[docs/SOURCE_PACKS.md](../../../../docs/SOURCE_PACKS.md#contributing-a-pack).
