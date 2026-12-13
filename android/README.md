# RailANC for Android

The phone version: an app that sets the Rail ANC's EQ and touch controls, and puts them back
automatically every time the earbuds connect. **In progress.**

- `core/`: the protocol in plain Kotlin (no Android parts). It mirrors `linux/railanc/` layer by layer
  and passes the same shared tests in `../spec/`. Run them with `./gradlew :core:test`.
- `app/`: the Android app (next step).

See [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).
