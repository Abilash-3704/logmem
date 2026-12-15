# logmem

A study of the hidden lookup cost of raw-log agent memory, and a memory layer (logmem) that tests whether background memory removes it.

## Study structure

**Benchmark**:
A set of Questions plus the environment the agent explores to answer them, e.g. CL-bench `database_exploration` or BIRD in Exploration Mode on one database.
_Avoid_: Task, dataset

**Question**:
One item from a Benchmark that the agent must answer.
_Avoid_: Task, instance, item

**Session**:
The complete, verbatim record of the agent answering one Question.
_Avoid_: Episode, trajectory, transcript

**Run**:
One pass through all Questions of a Benchmark, in a fixed order, under one Memory Setup, model and seed. Memory carries from Session to Session within a Run; each Run starts with empty memory.
_Avoid_: Trial, episode

**Validation Run**:
A Run made with real model calls only to check that a Memory Setup reproduces published scores. Costs money, so it is never part of the test suite.
_Avoid_: Integration test, smoke run

**Memory Setup**:
One of the conditions being compared: No Memory, ICL, Raw Log, Fact Sheet, or logmem.
_Avoid_: System, condition, variant, baseline

**Exploration Mode**:
Running BIRD with the database schema hidden, so the agent must discover it by querying. Not BIRD's standard setup.

**Exploratory Query**:
A query the agent runs to learn about the environment before giving its answer. The final answer does not count.

**Schema Change**:
The point in a Run where the database's layout changes underneath the agent (in CL-bench `database_exploration`, before Question 21).
_Avoid_: Drift, layout change, migration

## Memory

**Raw Log**:
Every Session stored verbatim and searchable, with nothing summarised or dropped.
_Avoid_: History, transcript store, L2

**Fact Sheet**:
A small, fixed-size set of Facts written between Sessions and loaded at the start of the next one.
_Avoid_: Notes, wiki, summary, L0

**Fact**:
One short claim on the Fact Sheet about the environment, linked to the place in the Raw Log it came from.
_Avoid_: Note, memory

**Index**:
Short pointers into the Raw Log for knowledge the Fact Sheet does not hold. Holds pointers, not content.
_Avoid_: Cache, L1

**Background Step**:
The work done after a Session ends, while nobody is waiting, that updates the Fact Sheet and Index.
_Avoid_: Dreaming, consolidation, sleep-time

**Stale Fact**:
A Fact that was true when written but no longer matches the environment.
_Avoid_: Outdated memory

## Measurements

**First-Step Time**:
Wall-clock time from the start of a Session to the agent's first Exploratory Query or answer. Where the lookup cost of memory shows up.

**Memory Time**:
Time spent inside memory tool calls during a Session, logged directly.
