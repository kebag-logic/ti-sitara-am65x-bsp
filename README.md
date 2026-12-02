# TI AM62x board support package

Build scripts, kernel patches, device trees, and Buildroot configuration support PocketBeagle 2, MYIR MYD-YM62X, and TI SK-AM62B-P1 boards.

## Quick start

1. Read the [Host prerequisites and source trees](docs/build/prerequisites.md) and [known documentation gaps](docs/README.md#known-gaps).
2. Select the [PocketBeagle 2](docs/audio/tdm8-pb2.md), [MYIR](docs/audio/tdm8-uac2.md), or [TI SK](docs/audio/tdm8-sk-am62b.md) build guide.
3. Follow its source, bootloader, kernel, root filesystem, and image steps from this repository's root.

Check the documentation locally with Python 3.10 or later. The checks use the pinned [markdown-it-py](https://github.com/executablebooks/markdown-it-py) CommonMark parser; the [documentation checks](docs/testing/documentation.md) page explains them.

```sh
python3 -m pip install --require-hashes -r tools/requirements.txt
python3 tools/check_doc_links.py
python3 tools/check_doc_style.py
python3 -m unittest discover -s tools -p 'test_doc_checks.py'
```

## Documentation

- [Complete documentation index](docs/README.md)
- [Board and silicon reference](docs/README.md#boards)
- [Build and recovery](docs/README.md#build-and-recovery)
- [Audio and networking](docs/README.md#audio-and-networking)
- [Validation records](docs/README.md#testing)
- [Resources and license details](docs/reference/overview.md)

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request: the workflow, the five required checks and how to run them locally, and the privacy rules. Agents also follow [AGENTS.md](AGENTS.md).

## License

See [LICENSE](LICENSE), [NOTICE](NOTICE), and [third-party licensing](docs/reference/overview.md#license).
