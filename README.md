# Daps2Docker

Create HTML, PDF, and other output formats for documents in a DAPS-compatible DocBook or
AsciiDoc documentation repository.

`daps2docker` runs the DAPS documentation toolchain inside a container using **Podman** (recommended, runs rootless without root/sudo) or **Docker**, eliminating the need to install complex documentation dependencies or distribution packages on your machine.

---

## Installation

The easiest way to install and use `daps2docker` as an ordinary user is via [`pipx`](https://pypa.github.io/pipx/), which installs the CLI in an isolated environment and adds `daps2docker` directly to your `PATH`:

```bash
# Install directly from the Git repository
pipx install git+https://github.com/openSUSE/daps2docker.git

# Or install from a local checkout
pipx install .
```

To upgrade later:
```bash
pipx upgrade daps2docker
```

### Prerequisites

You need a container engine installed:
* **Podman** (recommended): Runs rootless out of the box with no daemon required.
* **Docker**: If you prefer Docker, ensure the Docker daemon is running and your user is part of the `docker` group.

With Docker, containers run as your current user so generated files stay yours. With rootless Podman,
containers run as root inside the user namespace and no root or sudo is needed on the host.

On SELinux systems (Fedora, RHEL, etc.), the temporary staging mount is relabeled automatically:
Podman uses `relabel=private` and Docker uses the `:Z` volume suffix. No manual `chcon` is needed.

On the first run, `daps2docker` will download the documentation container image (~1.5 GB).

---

## Usage

Run `daps2docker` from anywhere:

```bash
# Build all DC files in a documentation directory (creates PDF, HTML, and bigfile by default)
daps2docker /path/to/doc-modular/en

# Build a specific AsciiDoc or DocBook source file
daps2docker /path/to/doc-modular/en/xml/main.xml html

# Build a specific DC file as HTML
daps2docker /path/to/doc-modular/en/DC-HA-introduction html

# Build a specific DC file as PDF and save to a custom output folder
daps2docker --outputdir=/tmp/my-docs /path/to/doc-modular/en/DC-HA-introduction pdf

# Build multiple formats
daps2docker -f html,pdf,epub /path/to/doc-modular/en/DC-HA-introduction
```

### Supported Formats

`daps2docker` supports all standard DAPS output targets:
* `html` (multi-page HTML)
* `single-html` (single-page HTML)
* `pdf` (PDF document)
* `epub` (EPUB ebook)
* `webhelp` (searchable web help)
* `text` (plain text)
* `bigfile` (single XML/DocBook source file)
* `package-html`, `package-pdf`, `package-src`

To see all available CLI options:
```bash
daps2docker --help
daps2docker --help-extended
```

---

## Configuration

`daps2docker` supports configuration via modern TOML files or legacy key-value configuration. Configuration files are loaded in order of increasing priority:

1. **System-wide**: `/etc/daps2docker/config.toml` (or `/etc/daps2docker/config`)
2. **Source checkout**: `config` in the root of a local checkout (legacy compatibility)
3. **User**: `~/.config/daps2docker/config.toml` (or `~/.config/daps2docker/config`)
4. **Repository-specific**: `.daps2docker.toml` (or `.daps2docker.conf`) in the root of the Git repository

### Example User Configuration (`~/.config/daps2docker/config.toml`):

```toml
# Choose preferred container engine: "podman" or "docker" (auto-detected if omitted)
container_engine = "podman"

# Default formats to build when none are specified on the command line
formats = ["html", "pdf"]

# Whether to automatically pull container updates (default: true)
autoupdate = true

# Whether to validate before building (default: true)
autovalidate = true
```

### Environment Variables

You can also configure behavior using environment variables:
* `CONTAINER_ENGINE`: Set to `podman` or `docker`
* `D2D_IMAGE`: Override the container image ID or tag
* `DAPS2DOCKER_DEBUG`: Set to `1` to enable verbose debug logging

---

## Local Development with `mise`

This project uses [`mise`](https://mise.jdx.dev/) for local Python environment and task management.

```bash
# Clone the repository
git clone https://github.com/openSUSE/daps2docker.git
cd daps2docker

# Install dependencies in editable mode into the mise virtualenv
mise run install-dev

# Run tests
mise run test

# Run linter and formatting checks
mise run lint
mise run format
mise run check
```

Alternatively, you can run `./daps2docker.sh` directly from a local checkout without installation.
The wrapper prefers the local `src/` tree; without a local checkout it uses an installed `daps2docker`.

---

## Troubleshooting

### `Permission denied` on Fedora/RHEL with SELinux

Older versions did not relabel the temporary bind mount. Update `daps2docker` and rerun; each run uses
a fresh temporary directory that is relabeled for the container. Check the denial with:

```bash
sudo ausearch -m avc -ts recent
```

### Building a single `xml/*.xml` file fails validation

A chapter such as `xml/printing.xml` is passed to DAPS with `-m` (MAIN file). It is not a standalone
document: entities, `xref` targets, and profiling are normally provided by the book and its DC file.
Build the DC file that includes the chapter instead, for example in `SUSE/doc-sle`:

```bash
daps2docker --outputdir /tmp/printing ./DC-SLES-administration html
```

Note that `-v` means **no validation**, while `-g` enables debug output.

---

## References

* Container Image: [susedoc/ci on Docker Hub](https://hub.docker.com/r/susedoc/ci) / [openSUSE Container Registry](https://registry.opensuse.org/)
* Container Definition: [openSUSE doc-ci repository](https://github.com/openSUSE/doc-ci)
