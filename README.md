# ShutEye

ShutEye closes the eye on the front of your Mac Studio or Mac mini: it switches off or dims the white status light, from the command line.

```
shuteye off          # dark
shuteye dim 20       # 20 %
shuteye on           # back to Apple's full brightness
shuteye night on     # off from 20:00 to 07:00, your setting during the day
```

macOS has no setting for this light. In a dark room, or on camera, it is the brightest thing in sight. The Mac's System Management Controller (SMC) drives the light, and the controller takes a brightness level when you know which key to write. ShutEye writes that one key, and only on the Macs it was tested on.

> **Warning.** ShutEye writes to your Mac's System Management Controller. It writes one key, checks every write and can always put the old value back, but you use it at your own risk. Nobody outside Apple knows how the controller stores this key. Read [How it is kept safe](#how-it-is-kept-safe) before you install.

## Which Macs

| Model identifier | Mac | Tested |
|---|---|---|
| `Mac17,14` | Mac Studio (M5 Max, 2026) | trial confirmed by eye, 3,000 clean writes in a row |
| `Mac16,10` | Mac mini (M4, 2024) | trial confirmed by eye, 30,000 clean writes in a row |

Run `sysctl -n hw.model` to see yours. On any other model every part of the tool refuses to write, the root helper included, and `install` stops before it asks for your password. To add a model, see [Adding another Mac](#adding-another-mac).

Inside, the parts keep the tool's older name `msm-front-light` (the helper, its socket, the launchd jobs and the Python file; `msm` is the author's initials), so the reviewed root helper did not have to change for the new name.

## How it works

In short: a small program that runs as root sets the light, a second program reads it without root, and a Python command line ties them together.

The details:

- **The key.** The light is channel 0 of the controller's light family. Its level is the key `LS0C`: type `ui16`, size 2, attribute byte `0xc4` (read, write, atomic). The tool writes the level as two equal bytes, `[v, v]` for v from 0 to 255, so `0x0000` is off and `0xffff` is full whatever byte order the controller uses. Dim levels follow a squared curve, so 50 % looks about half as bright.
- **The applied value.** `LS0P` (read-only, attribute `0x80`) reports what the channel puts out. The tool reads it as a second signal next to your eye and never writes it.
- **Reading needs no root.** `msm-front-light-read` talks to IOKit's `AppleSMC` user client as you. It is compiled without the write function, and a test checks that its binary has no write symbol.
- **Writing needs root**, so a root helper does it. `msm-front-light-helper` is about 270 lines of C plus `smc.c`. launchd starts it on demand through a socket and it exits after 10 idle seconds. It accepts two requests, `get` and `set <0-255>`, and answers with what it read back, its key and its version: `ok ffff key=LS0C v=2`.
- **The socket.** `/var/run/msm-front-light.sock`, created by launchd, owned by the user who installed it, mode `0600`. The helper also checks the caller's user id against the one in its root-owned launchd job.
- **The model table.** `models.inc` lists each model with its key, type, size, exact attribute byte, maximum and applied key. The C programs compile it in and the command line reads the same file.
- **The watcher.** Restarts, sleep and firmware may put the light back to full. `shuteye watch` checks every 30 seconds and right after a wake, and writes only when the light differs from your setting. `shuteye watcher on` runs it from login as a LaunchAgent (`launchd/msm.front-light-watch.plist`). It runs as you, not as root.

| Part | Runs as | Where |
|---|---|---|
| `shuteye`, the command (runs with `/usr/bin/python3 -I` from Xcode or the Command Line Tools; the file is `msm-front-light`) | you | a link in `~/.local/bin` to your clone |
| `msm-front-light-read` | you | `~/.local/bin/msm-front-light-read` |
| `msm-front-light-helper` | root, on demand | `/Library/PrivilegedHelperTools/` |
| its install record `msm-front-light-helper.sha256` | written by root at install | `/Library/PrivilegedHelperTools/` |
| helper job `msm.front-light-helper` | launchd | `/Library/LaunchDaemons/msm.front-light-helper.plist` |
| watcher `msm.front-light-watch` (optional) | you | `~/Library/LaunchAgents/msm.front-light-watch.plist` |
| your setting and the trial record | you | `~/Library/Application Support/msm-front-light/` |
| log | you | `~/Library/Logs/msm-front-light.log`; the helper logs to the system log |

## Install

You need one of the Macs above, macOS 26, the Xcode Command Line Tools (`xcode-select --install`) and an administrator password.

1. Clone the repository somewhere it can stay. The command in `~/.local/bin` is a link into this folder.

   ```bash
   git clone https://github.com/markussmueller/shuteye.git
   cd shuteye
   ```

2. Install the helper:

   ```bash
   ./shuteye install
   ```

   It copies every file the helper and the reader are built from, and both scripts root runs, into a new private folder and checks each one against `sources.sha256`. If a file differs, it stops and names it, before root is involved. It builds from those copies and compares the helper with the reference build (see [The two checks](#the-two-checks)). Then macOS shows its own administrator dialog naming the commit and the helper's hash. Only after that does it copy the reader and link `shuteye` into `~/.local/bin`. Add that folder to your `PATH` if it is not there yet.

3. Run the trial while you look at the light:

   ```bash
   shuteye trial
   ```

   The light goes off for 3 seconds twice and comes back. The trial records the old value first, prints `LS0C` and `LS0P` at every step, and writes the exact old value back at the end, also when you press Ctrl-C or close the terminal.

4. If the light went off twice and is back to normal, confirm it:

   ```bash
   shuteye confirm
   ```

   Until you confirm, the command line writes nothing but the trial and `restore`.

5. Choose a setting, and turn on the watcher so it holds:

   ```bash
   shuteye dim 20
   shuteye watcher on
   ```

From an SSH session there is no screen for the password dialog. Run `shuteye install --via-terminal` instead: it opens Terminal on the Mac's own screen with the same dialog.

### The two checks

The helper is built on your Mac from the reviewed sources. Two files say what "reviewed" means:

- **`sources.sha256`, a hard check.** It lists the SHA-256 of the C files, the headers, `models.inc`, `build.sh` and the two scripts root runs. `install` refuses unless every one of them matches, and names the file that does not. You can check it yourself with `shasum -a 256 -c sources.sha256`. `install` also refuses a checkout with uncommitted changes.
- **`helper.sha256`, the reference build.** It holds the hash of the helper built from those sources with Apple clang 21.0.0 (`clang-2100.4.1.1`), the linker `ld-27106.1` and the macOS 27.2 SDK: `481fb203bf6a5ebb7bd79967799d894b1371a3a232f8071222cc86249af51876`. The compiler, the linker and the SDK all leave their mark in the helper's bytes, so the same sources give the same hash only with the same tools. With the same tools, `install` says "The helper matches the reference build". With other tools your hash differs, and `install` says what your toolchain reports itself as and goes on, because the sources are the reviewed ones. If your toolchain reports itself as the reference's and the hash still differs, `install` refuses. The build uses the Xcode or Command Line Tools selected with `xcode-select`, never `DEVELOPER_DIR` or anything else from your environment.

Root then copies the helper into its own folder, checks that copy against the hash of the build, and records that hash and the hash of `sources.sha256` in `/Library/PrivilegedHelperTools/msm-front-light-helper.sha256`.

`shuteye doctor` compares the installed helper with that record:

- `ok  the installed helper is the one its install recorded (…), the reference build`, or `…, built on this Mac from the checked sources; the reference build is …`: both are fine. The second means the helper matches its install record and differs from the reference build.
- `ok  the installed helper is the reference build (…), installed before installs were recorded`: an install made before the record existed. Fine. It has no source list to compare, so it passes as long as it is the reference build in your clone's `helper.sha256`.
- `FAIL  the installed helper (…) is not the one its install recorded (…); it was replaced after the install`: the helper file changed after you installed it. Normal writes refuse until you reinstall, and `doctor` does not start it. Find out what replaced it first.
- `FAIL  the installed helper was built from other sources than … has now`: you updated your clone and the update changed the helper's sources or the root scripts. Run `shuteye install` again.
- `FAIL  helper job … is not the one install-helper.sh writes for uid …`: the launchd job was changed and may start another program. `doctor` does not start it. Find out what changed it, then reinstall.
- `FAIL  test switches set: …`: an `MSM_FRONT_LIGHT_*` variable is set in your environment. The tests use these to point the command at other files or another clock, so the other rows may not describe this Mac. Unset it and run `doctor` again.

These rows catch an accidental or out-of-date helper and a changed file. Anyone with root can change the helper, the job and the record together so that they agree again; no check after the install can catch that.

## Use

```
shuteye status [--json]      the saved setting, what the light reads now, the setup state
shuteye on | off | dim [1-100]
shuteye night on|off [--from HH:MM --to HH:MM]
shuteye apply                set the saved setting now, if the light differs
shuteye watcher on|off       the LaunchAgent that keeps the setting
shuteye restore              the value the trial recorded, or full; always works
shuteye doctor               check every part; changes nothing
shuteye uninstall [--anyway]
```

Every command takes `--dry-run`, which says what it would write or run and does not talk to the helper.

## Uninstall

```bash
shuteye uninstall
```

It stops the watcher, writes the light back (the value the trial recorded, or full) and checks it, then the administrator dialog removes the helper, its install record, its launchd job and the socket. Last it removes the reader, the command link and the watcher's LaunchAgent, and prints what the light reads.

If the light cannot be written back, the helper stays, so `shuteye restore` can try again. `shuteye uninstall --anyway` removes it regardless. When the uninstall stops early, the watcher is loaded again. Your setting stays in `~/Library/Application Support/msm-front-light/` and the log in `~/Library/Logs/`. Delete both by hand if you want them gone.

## Sleep and restart

- **Restart.** Expected to bring the light back to full. Not tested. The watcher starts at login and sets your setting again within seconds.
- **Sleep.** Not tested whether the controller keeps the level through sleep. The watcher notices a wake (a 5-second pause that took longer than 15 seconds) and checks at once.
- **Something keeps resetting the light.** After 3 rounds in a row that needed a write, or as soon as a write reads back wrong, the watcher stops writing and `status` says why. Choosing On, Dim or Off again lets it write again.

## How it is kept safe

- **Model allow-list.** Only the models in `models.inc` are touched. The helper reads `hw.model` itself and answers every request on any other Mac with an error, so launchd does not restart it in a loop.
- **One key.** The helper writes only the key its compiled-in table names for this model. Before any read or write it checks that the controller reports that key with exactly the table's type, size and attribute byte. It cannot name another key, write other bytes, read other keys or list keys.
- **Checked sources.** `install` refuses unless every file in `sources.sha256` matches and no other account can change the clone, its git folder or the command line (checked before git runs, which then reads only that git folder and its configuration; refused on a volume that ignores ownership), builds only from checked copies with an environment of its own, and root, which gets nothing from your environment, checks its own copy of the helper against the hash of that build and records it. Every normal write checks the installed helper against that record first, and `doctor` also checks the launchd job.
- **Write throttle.** The helper takes at most ten writes a second and one request per connection: at most 15 bytes of printable text, all of it within 2 seconds. The watcher writes only when the light differs, and stops after 3 rounds in a row that needed a write.
- **Trial with restore.** Nothing but the trial and `restore` writes before you confirm by eye. The trial records the old value before its first write and puts back the exact bytes, also after Ctrl-C, SIGTERM or a closed terminal. After a crash or power loss the record is still there and `restore` uses it.
- **Read-back.** Every write is read back. A level that does not match stops the command, and stops the watcher.

[SECURITY.md](SECURITY.md) has the full boundary: what a process running as you can do through the helper, and what it cannot.

## What we measured

These findings are here so the next person does not have to spend the same hours. All values come from the two Macs above.

**The light family.** The `LS` keys are the same on both Macs: same names, types, sizes and attributes. The Studio reports 2,263 controller keys and the mini 1,369.

| Key | Type | Attribute | Studio | mini | What it is |
|---|---|---|---|---|---|
| `LS0C` | ui16 | `c4` read, write, atomic | `ffff` | `ffff` | channel 0 level, the key this tool writes |
| `LS0P` | ui16 | `80` read | `434f` | `2fc2` | channel 0 applied value, read as a second signal |
| `LS0S` | ui16 | `c4` read, write | `4f43` | `c22f` | per-unit calibration (`LS0P` byte-swapped); never written |
| `LS1C`, `LS1S`, `LS1P` | ui16 | `c4`, `c4`, `80` | `ffff`, `8648`, `0000` | `ffff`, `9861`, `0000` | channel 1, applied value zero; most likely the amber recovery light |
| `LSLN`, `LSLB`, `LSLF` | ui16 | `c0` | `ffff`, `ffff`, `0000` | same | firmware presets for power-on and power-off, not the live level |

Values are as read before the tool's first write. `LS!`, `LSB!`, `LSSE` and `LSOF` are small flags of unknown purpose, and `LSCS`, `LSFD`, `LSFU`, `LSSB`, `LSOO`, `LSRB` and `LSUP` are function keys. The tool touches none of them.

**The applied value is not an absolute measure.** After `set 0`, `LS0P` always read `0000`. After `set 1` it read non-zero, but the number slides with time: on the mini it went from `0030` to `0029` over 3,000 writes, and in a control run with no writes at all it fell 9 steps in 15 minutes. So the tool asks `LS0P` only "zero when off, non-zero when on".

**Write counts.** A count writes `set 1` and `set 0` through the helper, checks every answer, reads `LS0P` on every 25th write and ends on off.

- Mac Studio: 3,000 of 3,000 answers exact, no refusal.
- Mac mini: 3,000 of 3,000, then 30,000 of 30,000 in 2 hours 20 minutes, 33,029 writes since that start-up. Every answer was exact, all 1,200 `LS0P` checks passed, and the helper's system log held exactly the expected writes and nothing else. The pace was about 3.5 writes a second, because each write is its own connection.

The only public report of a write limit is about fan keys on an M4 Max MacBook Pro, which refused writes after about 100 per start-up. `LS0C` on the mini showed no limit up to 33,029.

**Still unknown.** Whether the controller keeps `LS0C` in RAM or in flash, whether a restart or sleep resets it, how it behaves at more than 33,029 writes per start-up or at a sustained rate above 3.5 writes a second, and every model other than the two above.

## Adding another Mac

A new model means a new review of the key. Never write a controller key by hand to find out.

1. Build without installing anything: `./build.sh` puts both programs in `./build`.
2. Read your Mac's light family. This needs no root and writes nothing:

   ```bash
   ./build/msm-front-light-read keys --values LS
   ```

3. Compare with the table above. Your Mac is a candidate only if `LS0C` exists as `ui16`, size 2, attribute `c4`, reads `ffff` while the light is on, and `LS0P` reads non-zero.
4. Add one line for your model to `models.inc`, raise `MSM_FRONT_LIGHT_VERSION` in `version.h`, and update `sources.sha256` ([CONTRIBUTING.md](CONTRIBUTING.md) has the command).
5. Run the tests (see [CONTRIBUTING.md](CONTRIBUTING.md)), commit, then install from that commit and run `shuteye trial` while you watch the light. No blink means the key is wrong for your Mac: run `shuteye restore` and `shuteye uninstall`, and do not try another key.
6. Open a pull request with the `keys` output for the `LS` family and the trial's output.

## Credits

ShutEye is written from scratch. These public sources showed the way:

- LuxMini, a Mac app for the same light. Its public source (FSL-1.1) was read to learn the mechanism: a PWM channel on the SMC, written as `[v, v]`. No code was copied and its binary was never run.
- René Rebe's 2011 Linux patch for the Intel-era case LED (`applesmc-led`), which drove `LSLF`.
- studio-led by STRML, which drives `LSLN` on an M5 Ultra.
- smcled, whose note that sleep resets the light is not yet checked here.

## Roadmap

- A small menu bar app with On, Dim, Off and Off at night, on top of the same helper. It is next.
- More Mac models, each one after its own review and a trial by eye (see above).

## License

MIT, see [LICENSE](LICENSE). Changes are in [CHANGELOG.md](CHANGELOG.md).

ShutEye is not affiliated with the ShutEye sleep tracker app, or with Apple. Mac, Mac Studio and Mac mini are Apple's trademarks.
