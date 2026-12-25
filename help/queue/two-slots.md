---
id: queue.two_slots
name: Use both computers at the same time
aliases: [two slots, second computer, Mac and PC together]
what: "Lets the PC and the Mac each run one queue job at the same time. Off means one job in total, on either computer."
when: "Turn this on when jobs for the Mac and jobs for the PC wait for each other. It does nothing when no job is meant for the Mac. A job never moves to the other computer by itself."
cost: "It cannot be turned on yet. Stopping one of two jobs, closing the app and noticing a stuck job still need work."
where: "PC: Engine Settings, Mac pilot. Phone: Queue, The PC."
checked: "2026-12-24"
---

With this on, a problem on the Mac holds only the jobs for the Mac, and the PC goes on. The main Stop button stops the PC's job
and leaves the one on the Mac alone.

Turned off while both work, both jobs finish. After that one job runs at a time again.
