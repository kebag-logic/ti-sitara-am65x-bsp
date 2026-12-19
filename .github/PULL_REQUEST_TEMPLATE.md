## Summary

<!-- What changed and why? -->

Closes #

## Validation

<!-- The exact commands you ran and their results. -->

```sh
```

## Local CI (mandatory)

No pull request is reviewed or merged without a signed local CI run at its current head.

- [ ] Signed local CI run at the current head (act; every workflow, job and matrix leg: `make-check`, `privacy`): `HEAD_SHA`
- [ ] Manifest sha256: `MANIFEST_SHA256`
- [ ] Result: every job `success` / failed jobs: ...
- [ ] Pushed again after that run? Then a new signed run, and the three lines above updated.

Hosted GitHub Actions runs are informational and never replace this run.

## Review

- [ ] The signature verifies and the manifest names the current head
- [ ] Independent positive review
