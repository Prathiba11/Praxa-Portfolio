# Embedded C and C++

Personal reference summary. Embedded interviews assume fluent C, an
understanding of what the compiler does with your code on a small target, and
the judgement to know which language features are unsafe without an operating
system underneath.

## Core language points interviewers probe

### volatile

- **volatile** — tells the compiler that a variable can change outside the
  visible program flow, so every read and write must actually happen and cannot
  be cached in a register or optimised away.
- Use it for memory-mapped hardware registers, variables shared between an ISR
  and main code, and variables modified by DMA.
- **volatile is not a synchronisation primitive.** It does not make a
  read-modify-write atomic and does not order accesses between cores. A strong
  answer says this unprompted.

### Memory-mapped I/O

Peripherals are controlled by reading and writing registers at fixed addresses.
The usual pattern is a pointer to a `volatile` fixed-width type at the address
given in the reference manual, or a `struct` overlay of the register block
supplied by the vendor header. Struct overlays depend on padding and layout, so
vendor headers are normally preferred over hand-written ones.

### Bit manipulation

- Set: `reg |= (1u << n)`; clear: `reg &= ~(1u << n)`; toggle: `reg ^= (1u << n)`;
  test: `(reg >> n) & 1u`.
- Use unsigned operands. Shifting a signed value into the sign bit, or shifting
  by the type width or more, is undefined behaviour.
- **Read-modify-write hazard** — `reg |= mask` is a read, an OR and a write. If an
  ISR touches the same register in between, an update is lost. Many
  microcontrollers offer set/clear registers or bit-banding to avoid this.

### Fixed-width types

- `<stdint.h>` types such as `uint8_t`, `int16_t` and `uint32_t` state the size
  explicitly; plain `int` may be 16 or 32 bits depending on the target.
- **Integer promotion** — arithmetic on types narrower than `int` is performed in
  `int`. `uint8_t a = 200, b = 100; a + b` is 300, not 44, until it is stored back.
  A classic interview trap.

### Endianness and alignment

- **Endianness** — byte order of multi-byte values. Little-endian stores the least
  significant byte first (common on ARM Cortex-M and x86); big-endian stores the
  most significant first (traditional network byte order). CAN signal layouts can
  use either, so the database defines it per signal.
- Portable code serialises with shifts and masks rather than casting a buffer
  pointer to a wider type.
- **Alignment** — many cores require, or run faster with, values at addresses that
  are a multiple of their size. Casting a `uint8_t *` buffer to `uint32_t *` can
  fault on some cores and is also a strict-aliasing violation. `memcpy` into a
  local variable is the safe idiom and compilers usually optimise it well.

### Undefined behaviour

- **Undefined behaviour (UB)** — the standard imposes no requirement, and the
  optimiser is allowed to assume it never happens.
- Common examples: signed integer overflow, out-of-bounds access, reading an
  uninitialised local, null dereference, strict-aliasing violations, modifying a
  variable twice without a sequence point.
- Why it matters: code that "works" at `-O0` can break at `-O2`. Strong candidates
  mention compiler warnings, sanitisers on host builds, and static analysis as the
  defences.

## Memory: stack, heap and static

- **Stack** — automatic storage for locals and return addresses; fast and
  deterministic, but small on microcontrollers. Each RTOS task has its own stack.
- **Heap** — dynamic allocation via `malloc`/`new`.
- **Static storage** — globals and `static` locals, sized at link time and visible
  in the map file.

### Why dynamic allocation is avoided

- **Non-deterministic timing** — allocation time depends on heap state.
- **Fragmentation** — a long-running device can fail to allocate after days even
  with enough total free memory.
- **Failure handling** — there is often no sensible recovery when allocation fails.
- Safety-oriented coding guidelines restrict or forbid it. The usual compromise is
  allocate-at-start-up only, or fixed-size memory pools.

### Stack overflow

Silent corruption is the typical symptom. Defences: worst-case stack analysis
from the toolchain, stack painting with a known pattern and checking the
high-water mark, RTOS stack-overflow hooks, and an MPU guard region.

## Interrupts and ISRs

Rules a strong answer contains:

- Keep ISRs short: acknowledge the source, capture data, defer work to a task or
  main loop.
- No blocking calls, no `printf`, no dynamic allocation inside an ISR.
- Shared data must be `volatile` **and** protected, for example by briefly
  disabling interrupts or using atomic operations, when it is wider than one
  atomic access.
- In an RTOS, only call the ISR-safe API variants (in FreeRTOS, the `FromISR`
  functions).

## C++ on embedded targets

### The usual subset

- **Exceptions** — commonly disabled (`-fno-exceptions`) because of code size,
  unwinding tables and non-deterministic timing.
- **RTTI** — commonly disabled (`-fno-rtti`); `dynamic_cast` and `typeid` are lost.
- **Heap-using standard library** — `std::vector`, `std::string` and similar are
  avoided or used with custom allocators. `std::array` is fine.

### Features that are a genuine win

- **RAII** — resource acquisition is initialisation: a constructor acquires (a
  mutex, a chip-select line, an interrupt-disable section) and the destructor
  releases it, so the release cannot be forgotten on any return path.
- `constexpr` for compile-time tables and checks; `static_assert` for layout
  assumptions such as `sizeof` of a register struct.

## Common interview questions

- **"What does volatile do, and what does it not do?"** — Prevents optimising
  accesses away; does not provide atomicity or ordering.
- **"Write a macro or function to set bit n."** — Use unsigned literals,
  parenthesise macro arguments, prefer an inline function.
- **"Why not malloc on a microcontroller?"** — Determinism, fragmentation, failure
  handling, guideline compliance.
- **"Find the bug"** in an ISR that shares a 32-bit counter with main code on an
  8-bit MCU — a torn read; fix by disabling interrupts around the copy.

## Typical mistakes

- Treating `volatile` as thread safety.
- Using `int` where the width matters.
- Ignoring integer promotion and signed/unsigned comparison warnings.
