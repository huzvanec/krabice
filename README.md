<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.png">
    <img src="docs/logo-light.png" alt="A box with a star on it" width="200">
  </picture>
</p>

<h1 align="center">krabice</h1>

<p align="center">Let AI agents work on a project without permission prompts, and without access to the rest of your computer.</p>

A krabice (Czech for “box”) is a closed container for one project. Agents can do what they want inside, and see only the folders you add. You talk to them in your browser, in [T3 Code](https://github.com/pingdotgg/t3code). If you like T3 Code, give it a star on GitHub.

## Install

You need Debian 13 on a 64-bit Intel or AMD processor, and about 4 GB of disk space.

```
sudo apt install ./krabice_0.3.0_amd64.deb
```

New versions install the same way. Never run `krabice` itself with `sudo`.

## Start

```
krabice
```

This opens a screen that helps you sign in and make your first krabice. Everything on it is also a command:

```
krabice website open                        # start the krabice “website” and open it in the browser
krabice website folder add ~/code/docs      # let it see another folder
krabice website port add 5173               # see its web server at http://localhost:5173
krabice website bundle install latex        # add software
krabice website net internet off            # only allowed sites
krabice update                              # newest versions of everything
```

`krabice help` lists them all.

## Before you rely on it

- **Agents can change or delete everything in the folders you add.** Push your work, or keep a copy elsewhere.
- The internet is on at first, so an agent could send your project somewhere. Your computer and local network are closed.
- A krabice stops by itself after an hour without use. Your files and conversations stay.

## Documentation

- [Everyday use](docs/usage.md): starting, stopping, memory, updates, removing
- [Folders and backups](docs/folders.md)
- [Network and ports](docs/network.md)
- [Agents](docs/agents.md): sign-in, commits, several at once
- [Software](docs/software.md): bundles, Debian packages, containers, NVIDIA
- [Your own bundles, agents and skills](docs/own-bundles.md)
- [Security](docs/security.md): what is protected, and what isn't
- [Development](docs/development.md): building and tests

## License

Copyright (C) 2026 Jeme Studios. Free software under the [GNU GPL](LICENSE), version 3 or later, without any warranty. T3 Code, the agents and the other tools that krabice downloads have their own licenses.
