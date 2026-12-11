# Contributing

Bug reports and pull requests are welcome. Two kinds of change need more care than usual.

## Tests

```bash
python3 -m unittest tests/test_msm_front_light.py
/usr/bin/python3 -m unittest tests/test_msm_front_light.py
```

The tests build the C programs into a temporary folder and run everything against a fake controller (`fake_smc.c`). Nothing writes the real controller and nothing is installed. The command-line tests need a Mac listed in `models.inc`; elsewhere they are skipped. Keep `msm-front-light` working on Python 3.9: it runs with `/usr/bin/python3 -I`, so it imports nothing from its own folder.

## What decides what runs as root

More than the files in `sources.sha256` decides what runs as root:

- the C files, the headers, `models.inc`, `build.sh`, `install-helper.sh` and `uninstall-helper.sh`, all listed in `sources.sha256`;
- `sources.sha256` and `helper.sha256`, the two pins;
- the command line `msm-front-light` (and its link `shuteye`): its install, build and uninstall code picks the script root runs, its arguments and user id, and the build's environment, and it makes every check;
- `tests/`, which would notice a change to any of this, and `.github/`, which runs the tests.

A change to any of them gets the maintainer's review: `.github/CODEOWNERS` names these paths, and a test fails when a file in `sources.sha256` is missing there. Review a change to the command line's install, build or uninstall code as carefully as a change to a root script. `sources.sha256` does not cover it, so the install's source check passes either way.

## Changing a C file, models.inc or a root script

Any change to a C file, a header, `models.inc`, `build.sh`, `install-helper.sh` or `uninstall-helper.sh` changes what runs as root. If a C file or `models.inc` changed, raise `MSM_FRONT_LIGHT_VERSION` in `version.h`. Then update the source list:

```bash
shasum -a 256 build.sh fake_smc.c helper.c install-helper.sh models.h models.inc read.c smc.c smc.h smc_text.c uninstall-helper.sh version.h > sources.sha256
```

The source-list test fails until the list matches, and a new source file must be added to it and to `.github/CODEOWNERS`. `helper.sha256` holds the reference build. The maintainer updates it, with its `# reference build:` line, when a C file changes. If your compiler, linker and SDK are the ones on that line, put the hash `./build.sh` prints into it yourself. The reference-build test fails until the hash matches and is skipped with other tools.

## Proposing a Mac model

Follow "Adding another Mac" in the README. A pull request for a new model includes:

- the output of `./build/msm-front-light-read keys --values LS` from that Mac,
- the output of `shuteye trial` on that Mac, and whether you saw the light go off twice,
- the one new line in `models.inc`, with the new version and source list.

A model is added only when its key is `LS0C` with the same type, size and attribute as the tested Macs, or after a separate review of a different key.
