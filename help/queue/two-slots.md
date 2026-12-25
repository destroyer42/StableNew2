---
id: queue.two_slots
name: Use both computers at the same time
aliases: [two slots, second computer, Mac and PC together]
what: "Lets the PC and the Mac each run one queue job at the same time. Off means one job in total, on either computer."
when: "Turn this on when jobs for the Mac and jobs for the PC wait for each other. It does nothing when no job is meant for the Mac. A job never moves to the other computer by itself."
cost: "Off until you turn it on. It is new and has not been used with a real Mac job yet, so stay near for the first jobs."
where: "PC: Engine Settings, Mac pilot. Phone: Queue, The PC."
checked: "2026-12-25"
---

With this on, a problem on the Mac holds only the jobs for the Mac, and the PC goes on. The main Stop button stops the PC's job
and leaves the one on the Mac alone; it reads "Stop PC job" while both work.

The Mac's job has its own Cancel, on the PC and on the phone. A job that was not sent yet is cancelled. For one that was sent, the
PC only stops waiting: the Mac may still finish it, and the job keeps its place there until its result is read (Check again) or you
release it.

Closing the app while both work: a job that was not sent to the Mac waits in the queue for the next start, like the PC's job. One
that was sent stays open and holds only the Mac's place. "Cancel and return to queue" follows the same rule.

A job that is stuck on one computer does not stop the other. After a fault of the PC's graphics card the PC's jobs wait and the
Mac goes on. A job on the Mac that has not moved for half an hour, or is open for two hours, is reported in the log; it is
never sent again and never moves to the PC.

Turned off while both work, both jobs finish. After that one job runs at a time again.
