# Changelog

All notable changes to ShutEye. Versions follow [semantic versioning](https://semver.org).

## 0.1.0, unreleased

First public version: the command line and the root helper.

- `shuteye on`, `off`, `dim 1-100` and `night on|off`, with `status`, `doctor`, `restore` and `--dry-run` on every command.
- The trial: two blinks while you watch, the exact old value back, and `confirm` before any other write.
- The watcher, a LaunchAgent that keeps your setting from login on: `shuteye watcher on|off`.
- `install` and `uninstall` through the macOS administrator dialog. Install takes only a clean git checkout whose sources match `sources.sha256`, builds from checked copies, and compares the helper with the reference build `481fb203bf6a5ebb7bd79967799d894b1371a3a232f8071222cc86249af51876` (Apple clang `clang-2100.4.1.1`). Another compiler gives another hash: install says what the toolchain reports itself as and goes on. The build and root's script get nothing from your environment. Before git runs, install refuses a clone, git folder or command line another account can change, or one on a volume that ignores ownership; it then runs `/usr/bin/git` on exactly that git folder and its configuration alone (not yours or the system's), with `core.fsmonitor`, hooks, signature checks and object fetching off, and refuses a git configuration that includes another file or defines a filter, objects taken from another folder, and files git is told to skip. `uninstall` checks the clone the same way first, and the command line runs the clone's own reader build only while no other account can change it. Root writes only into root's own folders and records the installed helper's hash; `doctor` and every normal write check the helper against it (`restore` and uninstall's put-back step do not, on purpose), and `doctor` checks the launchd job file's exact text and fails while an `MSM_FRONT_LIGHT_*` test switch is set. The command line and the watcher run with `/usr/bin/python3 -I`.
- Tested on Mac Studio (`Mac17,14`, M5 Max) and Mac mini (`Mac16,10`, M4). Every other model is refused.
