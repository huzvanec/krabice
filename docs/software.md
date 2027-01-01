# Software

```
krabice website bundle install latex
krabice website apt install gnuplot figlet
```

`apt` installs Debian packages. They come back by themselves in a new container.

Bundles are sets of software that belong together:

| Bundle | Contents |
| --- | --- |
| `python` | uv. Ticked at first. Plain Python is always there |
| `web` | Node.js with npm, npx and pnpm, and Yarn, Bun and Deno |
| `build-tools` | gcc, g++, make, cmake and pkg-config |
| `java21`, `java25` | Java from Adoptium |
| `android` | Java 21, and an Android SDK that all krabice share. Gradle downloads it at the first build |
| `latex` | TeX Live with the usual packages, fonts and latexmk |
| `latex-host` | Your own TeX Live, read-only |
| `documents` | LibreOffice for the command line, poppler-utils, qpdf, and fonts as wide as those of Microsoft Office |
| `ocr` | Tesseract in English and Czech, Pandoc, ImageMagick, Ghostscript, FFmpeg, rsvg-convert and Graphviz. Other languages are packages such as `tesseract-ocr-deu` |
| `playwright` | Playwright CLI with Chromium, so agents can use a browser |
| `podman` | [Containers inside the krabice](#containers-in-a-krabice) |
| `nvidia` | [Your NVIDIA graphics card](#nvidia-graphics-cards) |

You can also [make your own](own-bundles.md).

## Containers in a krabice

After `krabice website bundle install podman` and a restart, agents can use `podman`, `podman build`, `podman-compose` and `systemctl --user`. The network rules apply to their containers too. The krabice is less protected against vulnerabilities in the kernel, so `krabice` asks first.

- With `internet` off, allow Docker Hub with `krabice website net allowed add podman`, and other registries by name.
- All containers share the krabice's memory limit, and don't start again by themselves. Services that an agent set up with systemd do.
- Images and volumes stay when you remove the bundle. To delete them, first run `podman system prune --all --volumes` in T3's terminal.
- If a container leaves files that you can't delete, use `podman unshare rm -r <file>`.

## NVIDIA graphics cards

After `krabice website bundle install nvidia` and a restart, programs can compute with CUDA, for example PyTorch. The krabice is less protected against vulnerabilities in NVIDIA's driver, so keep the driver up to date.

- Your computer needs NVIDIA's own driver, not `nouveau`, with its library for CUDA and `nvidia-modprobe`. `krabice` says what is missing.
- The krabice uses the driver of your computer. After an update of the driver, restart the computer.
- The driver decides which versions of CUDA work. The compiler `nvcc` isn't included.
- Only computing and encoding video work, not OpenGL or Vulkan.
- The krabice's memory limit doesn't cover the memory of the card.
- For a long calculation that you start yourself, set `krabice website idle never`.
