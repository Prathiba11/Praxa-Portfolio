# AUTOSAR and MISRA

Personal reference summary. Automotive embedded interviews assume you can sketch
the AUTOSAR Classic layered architecture, explain how Adaptive differs, and talk
about MISRA compliance as an engineering process rather than a list of rules.
Verify version-specific details against the current release documents.

## Part 1 — AUTOSAR

### What it is

AUTOSAR (AUTomotive Open System ARchitecture) is a development partnership of
OEMs, suppliers and tool vendors that publishes a standardised software
architecture and interfaces for ECUs. The aim is to separate application software
from the hardware and from basic services, so that software components can be
reused, supplied by different vendors, and integrated with standard tooling.

### AUTOSAR Classic Platform

Designed for deeply embedded, resource-constrained ECUs with hard real-time and
safety requirements, typically on microcontrollers. Configuration is largely
static and done at build time.

Layered architecture, top to bottom:

- **Application layer** — **software components (SWCs)** containing the
  functional logic. They communicate only through defined ports and interfaces,
  never directly with hardware.
- **Runtime Environment (RTE)** — generated middleware that implements the
  communication between SWCs, and between SWCs and basic software. It is what
  makes an SWC independent of where its peers are mapped (same ECU or across the
  network).
- **Basic Software (BSW)**, itself layered:
  - **Services layer** — operating system, communication services (COM, PDU
    router), memory services (NvM), diagnostic services (DCM, DEM), mode
    management, and others.
  - **ECU abstraction layer** — makes the ECU's peripherals and external devices
    accessible independently of where they are connected.
  - **Microcontroller Abstraction Layer (MCAL)** — drivers with direct access to
    the microcontroller's peripherals (DIO, ADC, CAN, SPI, PWM and so on). It is
    usually supplied by the silicon vendor.
  - **Complex Device Drivers (CDD)** — a sanctioned escape route for functionality
    with demanding timing or non-standard hardware, spanning from hardware up to
    the RTE.

Supporting concepts:

- **AUTOSAR OS** — based on the OSEK/VDX OS standard, with static configuration,
  priority-based scheduling, and extensions for timing and memory protection.

### AUTOSAR Adaptive Platform

Designed for high-performance computers: ADAS, infotainment, central and zonal
compute, often on multicore application processors with a POSIX-based operating
system.

- Applications are processes, typically written in C++.
- **ara::com** — service-oriented communication, commonly over SOME/IP on
  Ethernet; services can be discovered at runtime.

### Classic versus Adaptive in one table

| aspect | Classic | Adaptive |
|---|---|---|
| target | microcontroller ECU | high-performance processor |
| language | mainly C | mainly C++ |
| OS | OSEK-based AUTOSAR OS | POSIX-based OS |
| communication | signal-based (CAN, LIN, FlexRay, Ethernet) | service-oriented (SOME/IP) |
| configuration | static, build time | more dynamic, deployment time |
| typical use | body, powertrain, chassis | ADAS, central compute |

Vehicles normally run both: Adaptive on central compute, Classic on the many
smaller ECUs.

## Part 2 — MISRA

### What it is

MISRA C is a set of coding guidelines for C in critical systems, originally from
the motor industry and now used widely in safety-related embedded work. MISRA C:2012
is the widely referenced edition, extended by later amendments; MISRA C:2023
consolidates the 2012 edition and its amendments into one document. MISRA C++ has
its own guidelines, with MISRA C++:2023 the current edition for modern C++.

The goal is to avoid undefined, unspecified and implementation-defined behaviour,
and constructs that are commonly misunderstood.

### Rules and directives

- **Rules** — fully defined requirements that can, in principle, be checked from
  source code alone.
- **Directives** — guidelines that depend on information beyond the source, such
  as design documents or requirements, so compliance cannot be judged by a tool
  alone.

### Categories

- **Mandatory** — must always be followed; no deviation is permitted.
- **Required** — must be followed unless a formal, documented deviation is raised
  and approved.
- **Advisory** — recommended good practice; non-compliance should still be
  recorded, but a formal deviation is not required.

An organisation may re-categorise upwards (treat advisory as required) but not
downwards.

### Deviations and compliance

- A **deviation** documents why a required guideline is not followed in a
  specific case, the risk, and how it is mitigated, with approval. Hardware
  register access via casts is a classic legitimate case.
- MISRA Compliance (a companion document) defines how compliance should be
  claimed, including deviation records and re-categorisation plans.
- Claiming compliance means a process: agreed guideline set, enforced tooling,
  recorded deviations. A clean tool report alone is not a compliance claim.

### Static analysis tools

Generic categories: MISRA rule checkers, deeper semantic analysers that look for
runtime errors, and formal or abstract-interpretation tools that prove absence of
certain error classes. Commercial examples include Helix QAC, Polyspace, Coverity,
PC-lint Plus, Parasoft C/C++test, and LDRA; open-source options such as cppcheck
cover part of the guideline set. Run them in CI on every change, not before a
release.

### Relationship to ISO 26262

ISO 26262 Part 6 expects the use of coding guidelines and names MISRA C as an
example for C. MISRA itself does not make code safe; it is one piece of evidence
in a safety argument alongside requirements, design and testing. See the separate
ISO 26262 note.

## Common interview questions

- **"Draw the AUTOSAR Classic architecture."** — Application, RTE, BSW (services,
  ECU abstraction, MCAL), with CDDs on the side.
- **"What are the MISRA categories?"** — Mandatory, required, advisory, with what
  each means for deviations.

## Typical mistakes

- Claiming MISRA compliance from a tool report without a deviation process.
- Suppressing warnings inline without a recorded deviation.
- Describing Adaptive as "the replacement for Classic".
