# Hardware Integration and Testing

Personal reference summary. Interviews for embedded roles assume you can bring up
a board, debug at the signal level, explain the common serial buses, and describe
a test strategy that runs from the developer's laptop through to a
hardware-in-the-loop rig.

## Serial buses

### UART

- **UART** — asynchronous point-to-point serial: TX and RX lines, no shared clock.
  Both ends must agree on baud rate, data bits, parity and stop bits (for example
  115200 8N1).
- Typical faults: baud mismatch (garbage characters), crossed TX/RX, missing
  common ground, voltage-level mismatch.

### SPI

- **SPI** — synchronous, full-duplex, one controller and one or more peripherals.
  Lines: clock (SCLK), controller-out (MOSI/COPI), controller-in (MISO/CIPO), and a
  chip select per peripheral.
- Fast and simple; no addressing or acknowledgement in the protocol itself.
- Four modes defined by clock polarity and phase (CPOL/CPHA); a mode mismatch is
  the classic bring-up bug.

### I2C

- **I2C** — synchronous, half-duplex, two wires (SDA, SCL) with open-drain lines
  and pull-up resistors, multiple devices addressed by 7-bit (or 10-bit) address.
- Every byte is acknowledged, so a missing device shows up as a NACK.

### CAN

- **CAN** — multi-drop differential bus (CAN_H, CAN_L) with message-based,
  priority-arbitrated frames. The lower identifier wins arbitration without
  corrupting the frame.
- Built-in error detection (CRC, acknowledgement, bit stuffing) and fault
  confinement: nodes move through error-active, error-passive and bus-off states.
- Needs 120-ohm termination at each end of the bus; roughly 60 ohms measured
  across CAN_H and CAN_L on an unpowered, correctly terminated bus is the usual
  quick check.
- No authentication by design; see the in-vehicle networks note for the security
  side.

## Lab instruments

- **Oscilloscope** — analogue view of signals over time: rise times, ringing,
  noise, voltage levels, timing between events. Use it when you suspect the
  electrical signal itself.
- **Logic analyser** — many digital channels with protocol decoders for UART, SPI,
  I2C and CAN. Use it when you need to see what bytes were sent and in which order.
- **GPIO toggling** — set a spare pin at ISR entry and clear it at exit, then
  measure on a scope. Cheap, precise timing measurement with no debugger overhead.

## Debugging

- **JTAG** — the IEEE 1149.1 test access port, later used widely for on-chip debug.
  Four or five signals.
- **SWD** — Serial Wire Debug, ARM's two-wire alternative (SWDIO, SWCLK) on
  Cortex-M devices.
- Debug probes (for example SEGGER J-Link or ST-LINK) with GDB or an IDE give
  breakpoints, single stepping, memory and register views, and flash programming.
- **Trace** — instruction or data trace (ETM, ITM/SWO on Cortex-M) shows behaviour
  without halting the core, which matters for real-time bugs that disappear when
  you stop at a breakpoint.
- Production devices should have debug access locked or authenticated; an open
  debug port is a common security finding.

## Bootloaders and updates

- **Bootloader** — a small program that runs first, checks the application, and
  either starts it or stays resident to receive a new image (over UART, CAN/UDS,
  USB or Ethernet).
- Design points: integrity check (CRC) and authenticity check (signature) before
  jumping to the application; a dual-bank or A/B layout so a failed update can
  fall back; never overwrite the bootloader in the field without a recovery path.
- **Secure boot** — a chain of trust in which each stage verifies the signature of
  the next, anchored in immutable code or a hardware security module.

## Test levels: MIL, SIL, HIL

- **Model-in-the-loop (MIL)** — the control model (often Simulink) is tested
  against a plant model, all in simulation.
- **Software-in-the-loop (SIL)** — generated or hand-written production code,
  compiled for the host, runs against the simulated plant.
- **Hardware-in-the-loop (HIL)** — the real ECU is connected to a real-time
  simulator that emulates sensors, actuators and the rest of the vehicle network.
  Allows repeatable testing of fault cases that are dangerous or impractical in a
  vehicle. dSPACE, Vector and NI are well-known HIL vendors.

Each level moves closer to reality and becomes more expensive per test, so the
rule of thumb is to find as many defects as possible at the cheaper levels.

## Unit testing and CI for embedded

- **Host-based unit testing** — compile modules for the PC with a test framework
  (Unity, CppUTest, GoogleTest) and run them in milliseconds.
- **Hardware abstraction** — put register access behind a thin interface so it can
  be replaced by a fake or mock; this is the design decision that makes host
  testing possible.
- **CI pipeline** — build for every target configuration, run static analysis and
  MISRA checks, run host unit tests, then flash and smoke-test on a board farm or
  HIL rig. Containers (Docker) pin the cross-toolchain versions so builds are
  reproducible.

## Embedded Linux, briefly

- Runs on application processors with an MMU; uses a bootloader such as U-Boot, a
  device tree to describe hardware, kernel drivers, and a root filesystem.
- **Yocto Project** — a framework for building custom Linux distributions from
  layers and recipes, with reproducible images and an SDK. Buildroot is the
  simpler alternative.

## Common interview questions

- **"The CAN bus shows errors. Where do you start?"** — Termination resistance,
  bit-rate configuration, ground, scope on CAN_H/CAN_L, then error counters.

## STAR-style answer structure for embedded roles

- **Situation** — product, ECU or board, constraints (timing, memory, standard).
- **Task** — your responsibility, stated precisely.
- **Action** — the technical steps: measurements taken, hypotheses ruled out,
  tools used, design change made.
- **Result** — a concrete, verifiable outcome (defect closed, test automated, cycle
  time reduced), plus what you would do differently.

Rule of thumb: interviewers weight the Action section most; name instruments and
evidence, not just conclusions.

## Typical mistakes

- Reaching for the debugger before checking power, clock and reset.
- Debugging timing issues with breakpoints.
- Forgetting termination or pull-ups.
- Testing only on hardware because the code was never written to be testable.
