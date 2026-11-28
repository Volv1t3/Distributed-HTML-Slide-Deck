# Stage G web UI demonstration

This guide is completed by issue #73. It currently records the demo accounts.

## Demo accounts

The web UI offers exactly two preprovisioned accounts from
`fixtures/auth/catalog-v1.json`:

| Account | Email | Demo password |
| --- | --- | --- |
| Santiago | `santiago@example.test` | `Santiago-Classroom-4` |
| Sofia | `sofia@example.test` | `Sofia-Classroom-1` |

These are test-only classroom credentials; the Stage E/F scenarios scan every
artifact for them. Mateo and Elena remain in the catalog for the existing
scenarios and tests but are not offered by the UI.

### Catalog fingerprint change

Stage G appended Santiago to the frozen catalog, which changes its
fingerprint. Replicas activate the catalog through a replicated command, so a
replica whose disk still holds the earlier activation reports
`AUTH_CATALOG_MISMATCH` and never becomes auth-ready. Start the demo from a
clean cluster:

```sh
python3 cluster.py down
python3 cluster.py up --local
```

To upgrade an existing cluster in place instead (as the Stage F legacy
upgrade scenario does), start the upgraded replicas with
`AUTH_CATALOG_PATH` pointing at the catalog that cluster originally
activated. That cluster then keeps its earlier accounts and has no Santiago.
