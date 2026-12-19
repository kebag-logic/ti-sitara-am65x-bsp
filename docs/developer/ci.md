# Continuous integration

## Local CI (mandatory)

No pull request is reviewed or merged without a signed local CI run at its current head.

- The maintainers' runner executes every step of every job of both workflows on one of their own hosts, for the `push` and the `pull_request` event. It uses no container and no act.
- Steps that only prepare a hosted runner, such as installing packages, are skipped; the run's log names each one.
- The maintainers' signing tool writes a manifest of the head, the base, each workflow file's sha256 and each job's result, then signs it.
- The pull request records the head, the manifest's sha256 and the result: every job `success`, or the jobs that failed.
- A new push needs a new signed run. A run of an earlier head is not evidence for the current one.
- Reviewers who hold the maintainers' public key check the signature, and that the manifest names the current head. The key is not in this repository.
- GitHub Actions may still run the same workflows. Those runs are informational: nobody waits for them, and they never replace the signed local run.

### Replay a job with act

Anyone can replay the jobs with [act](https://github.com/nektos/act). You need act 0.2.89, Docker, `gh` and `jq`.

Check out the pull request's head and fetch the branch it targets. From the repository root, write the event, with the pull request's own base:

```sh
pr=PR_NUMBER
event=$(mktemp)
gh pr view "$pr" --json number,title,body,headRefName,headRefOid,baseRefName,baseRefOid |
  jq '{pull_request: {number, title, body, head: {ref: .headRefName, sha: .headRefOid},
    base: {ref: .baseRefName, sha: .baseRefOid}}}' >"$event"
git cat-file -e "$(jq -r .pull_request.base.sha "$event")" &&
  [ "$(jq -r .pull_request.head.sha "$event")" = "$(git rev-parse HEAD)" ] && echo ready
```

After `ready`, replay the privacy scan:

```sh
act pull_request -j privacy -e "$event" -P ubuntu-24.04=catthehacker/ubuntu:full-latest
```

The event carries the title, body and branch, so `privacy` scans them as GitHub would.

`make-check` needs more than Docker's default permissions, on any host: [its options](#replaying-make-check-with-act) give the job the host's devices and processes. Replay only code you have read that way.

An outside contributor can post the result of `privacy` and of `make check` run on their host. A maintainer then makes the signed run.

## The workflows

GitHub Actions runs two workflows: [`checks.yml`](../../.github/workflows/checks.yml) on every pull request and every push to `main`, [`privacy.yml`](../../.github/workflows/privacy.yml) on every pull request.

| Job | When | What |
|---|---|---|
| `make-check` | each pull request and each push to `main` | patches a kernel tree (`./build-tdm8-uac2-pb2.sh shim`), clones the flexPTP fork at its pin, then runs `make check`: every [offline test](offline-tests.md), the version gate and the documentation checks |
| `privacy` | each pull request | [the privacy scan](#the-privacy-scan) of every commit of the pull request, and of its title and body |

An edit of a pull request's title or body runs the privacy scan again. It has a workflow of its own, so the edit leaves the `make-check` result in place.

Neither job uses a secret, reaches a board or publishes anything. The workflow's token can only read the repository; the checkout does not keep it.

No image is built: a release build takes Buildroot an hour, and [the container](../build/container.md) and its receipt cover it.

## Replaying `make-check` with act

A hosted runner is a whole VM. Under [act](https://github.com/nektos/act), `make check` needs three container options to see the same machine:

```sh
act pull_request -j make-check -P ubuntu-24.04=catthehacker/ubuntu:full-latest \
  --privileged --container-options "--pid=host -v /dev:/dev"
```

| Option | What needs it |
|---|---|
| `--privileged` | the loop devices of `tools/test_growrootfs.py`, and `unshare` for the namespace tests |
| `-v /dev:/dev` | the partition nodes, such as `/dev/loop0p2`, that the host's udev makes after the container starts |
| `--pid=host` | a PID 1 that reaps exited processes, which the start-up tests wait for, and the NAPI kernel threads the veth test reads |

Without them, the job's setup steps pass and `make check` fails. With them, the job gets the host's devices and processes, so run it on a host that may run root tests.

## The privacy scan

[`tools/check_privacy.py`](../../tools/check_privacy.py) refuses a pull request that would publish a private identifier.

It reads every added line, message, author and committer of every commit: a public branch shows each commit, not only the sum.

Of a merge, it reads what the merge adds to git's own merge of its parents. Of a pull request, it also reads the title, body and branch name.

It knows two kinds of rule.

Shapes: home and scratch paths, private IPv4 addresses, unicast MAC addresses and the clock identities and IPv6 addresses made from them, USB serial paths, e-mail addresses outside the project's domains.

So a commit's author and committer need an address of those domains or GitHub's noreply one.

The script lists the exceptions, each with its reason.

Words: [`tools/privacy-words.sha256`](../../tools/privacy-words.sha256) holds the sha256 of each word kept out of the tree, such as the names of hosts and labs. It never holds the word.

A token matches when its hash is listed: a word in any case or exactly as written, the start of a word, or two or three words in a row.

So does each part of a token split at `.`, `-`, `_` or a camelCase join.

A finding names the commit, the file and line, and the rule, never the text, so the job's public log does not publish what it found.

To add a word, run `python3 tools/check_privacy.py --hash WORD`, with `--kind prefix`, `exact` or `phrase` if needed. Add the line it prints to the list, and nothing else. It refuses a word that no line could match.

The workflow runs the scanner and the list of the pull request's base, so a pull request cannot weaken them.

Run the scan before you push: `python3 tools/check_privacy.py --commits origin/main..HEAD`.

What it cannot do:

- A hash hides a word from a reader, not from a guess: anyone can hash a candidate and look for it in the list.
- It does not read binary files; their bytes match shapes by chance.
- It does not judge what is already on `main`.
- A pull request can change `privacy.yml` itself; review must catch that.
- It knows the words in its list and the shapes above. Reading the change in review stays the real check.
