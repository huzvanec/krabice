# Development

`bin/krabice` runs from the source folder, without installing. To build the package into `dist/`:

```
sudo apt install debhelper dh-python
./build-deb
```

## Tests

```
python3 -m pytest tests/test_logic.py      # fast
python3 -m pytest tests                    # starts real krabice, takes about 20 minutes
```

Run them as an ordinary user, with the project in your home. They keep their files in `.tests` and remove them again. They use the same Podman storage as your own krabice, but don't change what is there. One new base can stay.

To test an installed package, set `KRABICE_TEST_SOURCE=/usr/share/krabice` and copy `tests` and `pyproject.toml` to a folder of their own.

## krabice in a krabice

`krabice` itself also works in a krabice with the `podman` bundle:

```
krabice website apt install python3-rich python3-textual python3-tomlkit
```

It needs a base of its own there, about 800 MB.
