# ShutEye 0.1.0

ShutEye closes the eye on the front of your Mac Studio or Mac mini: it switches off or dims the white status light from the command line. macOS has no setting for it.

## What's in it

- `shuteye off`, `shuteye dim 20`, `shuteye on`, and `shuteye night on` for dark from 20:00 to 07:00.
- A trial that blinks the light twice while you watch and writes the exact old value back, before anything else may write.
- A watcher that keeps your setting after a wake or a restart.
- A root helper of about 270 lines of C that can write one controller key and nothing else, built on your Mac and installed only when every source file matches its pinned SHA-256.

## Tested on

- Mac Studio, `Mac17,14` (M5 Max, 2026)
- Mac mini, `Mac16,10` (M4, 2024)

Every other model is refused. The README explains how to propose one.

## Before you install

ShutEye writes to the System Management Controller, at your own risk. Restart and sleep behaviour is not tested yet. `install` checks every source file against `sources.sha256` and builds the helper on your Mac. With a compiler other than Apple clang 21.0.0 (`clang-2100.4.1.1`) your helper's hash differs from the reference build; `install` says what your toolchain reports itself as and goes on.

## Install

```bash
git clone https://github.com/markussmueller/shuteye.git
cd shuteye
./shuteye install
shuteye trial
shuteye confirm
```

Full instructions, the measured findings and the safety design are in the README.
