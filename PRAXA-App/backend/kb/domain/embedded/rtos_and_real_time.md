# RTOS and Real-Time Systems

Personal reference summary. Interviews assume you can explain what "real-time"
actually means, how a priority-based scheduler behaves, and how to share data
between tasks and interrupts without races, deadlocks or missed deadlines.

## What real-time means

- **Real-time** — correctness depends on *when* a result is produced, not only on
  what it is. It means predictable, not necessarily fast.
- **Hard real-time** — a missed deadline is a system failure (airbag deployment,
  motor commutation).
- **Soft real-time** — a missed deadline degrades quality but is tolerable
  (audio glitch, UI lag).
- **Determinism** — bounded, repeatable timing. The property reviewers care about
  more than average speed.

## Bare-metal versus RTOS

- **Super-loop** — one `while(1)` loop plus interrupts. Simple, small and easy to
  reason about for few activities; becomes hard to maintain when timing
  requirements diverge.
- **RTOS** — a small kernel providing tasks, a scheduler, and synchronisation
  primitives. Worth it when there are several concurrent activities with
  different rates and priorities.
- Rule of thumb: the moment you are writing your own scheduler inside a
  super-loop, consider an RTOS.

## Scheduling

### Preemptive priority scheduling

The highest-priority task that is ready always runs. A higher-priority task
becoming ready (for example, released by an ISR) preempts the running one
immediately. Equal-priority tasks may be time-sliced (round-robin), depending on
configuration. This is the default model in FreeRTOS, Zephyr, and the AUTOSAR OS.

### Rate-monotonic idea

- **Rate-monotonic scheduling (RMS)** — for periodic, independent tasks with
  deadlines equal to their periods, assign priority by rate: the shorter the
  period, the higher the priority. It is optimal among fixed-priority schemes
  under those assumptions.
- The Liu and Layland utilisation bound gives a sufficient (not necessary) test:
  n tasks are schedulable if total utilisation is at most n(2^(1/n) - 1), which
  tends towards roughly 69% as n grows. Above the bound, response-time analysis
  can still prove schedulability.
- **Earliest deadline first (EDF)** — dynamic priority by nearest deadline; can
  reach full utilisation in theory, but is less common in commercial RTOSes and
  degrades less predictably under overload.

### Deadlines, jitter and WCET

- **Deadline** — the latest time a job must complete.
- **Jitter** — variation in release or completion time. Control loops are often
  more sensitive to jitter than to a constant delay.
- **Worst-case execution time (WCET)** — the longest a piece of code can take on
  the target. Measured (instrumentation, trace) or derived by static analysis
  tools. Caches, pipelines and interrupts make it hard to bound tightly.
- **Response time** — WCET plus interference from higher-priority tasks and ISRs
  plus blocking time. Schedulability analysis checks response time against the
  deadline.

## Kernel objects

- **Task (thread)** — an independent flow of control with its own stack and
  priority. States: running, ready, blocked, suspended.
- **Binary semaphore** — signalling; typically an ISR "gives" and a task "takes"
  to defer work.
- **Counting semaphore** — counts events or available resources.
- **Mutex** — mutual exclusion with ownership: only the holder may release it, and
  it usually supports priority inheritance. Not for use from ISRs.
- **Queue** — copies fixed-size messages between tasks or from ISR to task;
  decouples producer and consumer and is often the cleanest design.

The difference between a mutex and a binary semaphore is a standard question: a
mutex protects a resource and has an owner; a semaphore signals an event and has
no owner.

## Priority inversion

- **Priority inversion** — a high-priority task waits for a resource held by a
  low-priority task, while a medium-priority task preempts the low one, so the
  high task is effectively blocked by an unrelated medium task for an unbounded
  time.
- The Mars Pathfinder resets in 1997 are the well-known example, resolved by
  enabling priority inheritance on a mutex.
- **Priority inheritance** — the holder temporarily inherits the priority of the
  highest waiter. Bounds the inversion; simple; does not prevent deadlock.
- **Priority ceiling protocol** — a resource has a ceiling priority equal to its
  highest user; taking it raises the holder to the ceiling. Prevents chained
  blocking and some deadlocks. The AUTOSAR OS resource mechanism is based on a
  ceiling approach.

## Deadlock and other concurrency hazards

- **Deadlock** — tasks wait on each other's resources forever. Prevent by a global
  lock ordering, holding one lock at a time, or timeouts on acquisition.
- **Race condition** — the outcome depends on interleaving. Look for unprotected
  read-modify-write on shared data.

## Watchdogs

- **Watchdog timer** — hardware that resets the system unless it is periodically
  serviced ("kicked").
- A good design kicks the watchdog only when *all* critical tasks have reported
  progress, not from a timer ISR that runs even when tasks are stuck.
- Record the reset cause at start-up so field failures are diagnosable.

## FreeRTOS concepts worth knowing

- Configuration lives in `FreeRTOSConfig.h` (tick rate, priorities, heap scheme,
  hooks).
- ISR-safe API variants end in `FromISR` and use a "higher priority task woken"
  flag to request a context switch on exit.

## Common interview questions

- **"Explain priority inversion and how to fix it."** — Three tasks, one shared
  resource, inheritance or ceiling, and where it matters in practice.
- **"Mutex or semaphore?"** — Ownership, inheritance, ISR use.
- **"How do you pass data from an ISR to a task?"** — Queue or semaphore with the
  ISR-safe API, minimal work in the ISR.
- **"How would you know if your system meets its deadlines?"** — WCET measurement
  or analysis, response-time analysis, trace tools, margin targets.

## Typical mistakes

- Assigning priorities by "importance" rather than timing constraints.
- Calling blocking APIs from ISRs.
- Using a binary semaphore as a mutex and losing priority inheritance.
- Servicing the watchdog from a periodic interrupt.
- Undersized task stacks with no overflow detection.
