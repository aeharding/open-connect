<h1>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/wordmark-dark.svg">
  <img alt="Mazda Open Connect" src="docs/assets/brand/wordmark-light.svg" width="560">
</picture>
</h1>

> [!WARNING]
> **Open Connect is archived.** Follow [Greenlight](https://github.com/aeharding/greenlight) and [mzd-kit](https://github.com/aeharding/mzd-kit) for ongoing work. Neither project is ready for public testing yet; please give them a few weeks.

Make your Mazda Connect infotainment screen faster, more capable, and customizable. Plug-and-play USB install.

Supports Mazda Connect **74.00.324 NA N** (`74.00.324A NA`), **74.00.324 EU N** (`74.00.324A EU`), and **74.00.333 4A N** (`74.00.333A ADR`) — see [Releases](https://github.com/aeharding/open-connect/releases) for the latest development prerelease (bench-verified on NA; offline/QEMU-verified on EU & ADR; real-car qualification pending).

[Owner guide](https://aeharding.github.io/open-connect/) · [Quick start](https://aeharding.github.io/open-connect/usb-installer/) · [Settings](https://aeharding.github.io/open-connect/settings/) · [How it works](https://aeharding.github.io/open-connect/how-it-works/) · [Releases](https://github.com/aeharding/open-connect/releases)

## Developing

Build the USB bundle and run host tests offline (with the development environment installed):

```sh
make release OUT=runs/my-release
.venv/bin/python tests/run_offline.py
```

| Path | Purpose |
| --- | --- |
| [cmu/](cmu/) | Target code and Mazda UI integration |
| [tooling/open_connect/](tooling/open_connect/) | Host bench CLI and capture tools |
| [tests/](tests/) | Offline host checks |
| [Makefile](Makefile) | Native build and USB packaging |
| [docs/](docs/index.md) | Owner guide and research |

[Development guide](docs/development.md) · [Bench setup](docs/bench-setup.md) · [CMU research](docs/cmu/index.md) · [Contributing](CONTRIBUTING.md) · [Roadmap](PLAN.md) · [Issues](https://github.com/aeharding/open-connect/issues)

## License

Original work: **AGPL-3.0-or-later** ([LICENSE](LICENSE)); third-party boundaries: [THIRD_PARTY.md](THIRD_PARTY.md).
OEM firmware, credentials and raw captures are never published here.
