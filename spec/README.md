# spec: data shared by the Linux and Android versions

No code here, only data. Both test suites read these files, so the two versions can't drift apart.

| Path | What | Written by |
|---|---|---|
| `profiles/*.toml` | settings files; both versions read this format | by hand |
| `vectors/peq.json` | input and output of Airoha's real EQ library | PairFree (from the real library) |
| `vectors/frames.json` | single frames and payloads | `linux/tools/make_vectors.py` |
| `vectors/conversations/hw-*.txt` | conversations recorded from the real earbuds | real hardware, never regenerated |
| `vectors/conversations/sim-*.txt` | conversations with the simulated earbuds | `linux/tools/make_vectors.py` |
| `vectors/conversations/index.json` | what each conversation does and the expected results | by hand |

See [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md) and [docs/CONTRIBUTING.md](../docs/CONTRIBUTING.md).
