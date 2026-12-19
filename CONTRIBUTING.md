# Contributing

Open a pull request against `main` from a branch of your own.

Before you push, run the [offline tests](docs/developer/offline-tests.md), the [documentation checks](docs/testing/documentation.md) and the [privacy scan](docs/developer/ci.md#the-privacy-scan).

## Local CI (mandatory)

No pull request is reviewed or merged without a signed local CI run at its current head. Each new push needs a new signed run.

The maintainers' runner executes every workflow and job. The pull request records the head, the manifest's sha256 and the result; the [template](.github/PULL_REQUEST_TEMPLATE.md) has the lines.

Reviewers check that the signature verifies and that the manifest names the current head.

Hosted GitHub Actions runs are informational: nobody waits for them, and they never replace the signed local run.

[Continuous integration](docs/developer/ci.md#local-ci-mandatory) says what the run covers, and how to replay a job with act.
