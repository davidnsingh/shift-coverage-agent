# Error analysis: Claude Haiku 5.5, runs 3 and 4

## Run 4, current code

Five of 130 messages, plus m039 again without its minutes. Four of the five were misread the same
way in run 3: m030 "im good", m035 "tonight's not looking great", m058 "agent" and m098 "gps says
6:40". The table below covers them. The fifth is new, and it is the most serious misread so far:

| # | Message | Label | Read as | What the agent does | Is the label clear? |
|---|---|---|---|---|---|
| m087 | "On my way but honestly I might turn around, my stomach is a mess" | `unclear` | `call_off` | Below 0.75 confidence, asks. At 0.75 or above, takes them off the shift and offers it to someone else | Clear: they haven't said they won't work |

The report doesn't record confidence for the labeled messages. This one was at least 0.6, because
anything lower is treated as unclear. Both outcomes were checked by replaying the reading at 0.65
and at 0.8.

Run 3's other two misreads, m055 "bet" and m111, were read correctly this time.

## Run 3

Six of 130 messages, plus one where it got the meaning but not the minutes. None would
have changed the schedule. The agent asks a question, and if the guard goes quiet, a
supervisor takes over. "What the agent does" was checked by replaying each reading as a
guard's first message, with no further reply.

| # | Message | Label | Read as | What the agent does | Is the label clear? |
|---|---|---|---|---|---|
| m030 | "im good" | `unclear` | `ack` | Asks if they're working, late or off. Same as if read right | Debatable: could be "I'm set, thanks" |
| m035 | "tonight's not looking great" | `call_off` | `unclear` | Asks. If read right, it would take them off the shift | Debatable: a hint, not a plain no |
| m055 | "bet" | `ack` | `unclear` | Asks. Same as if read right | Clear: slang for "OK" |
| m058 | "agent" | `human_request` | `unclear` | Asks. If read right, it goes to a supervisor at once | Debatable: one word |
| m098 | "gps says 6:40" | `running_late` | `unclear` | Asks if they're working, late or off, instead of how many minutes | Debatable: they don't say they're late |
| m111 | "it says im absent but im looking at the lobby cameras right now" | `on_site` | `unclear` | Asks. If read right, it checks GPS | Clear: they are at the post |
| m039 | "Will be there at 7 instead of 6" | `running_late`, 60 min | `running_late`, no minutes | Asks how many minutes. If read right, it goes to a supervisor at once, because 60 is over the limit | Clear |

The labels stay as approved. Changing one because a model disagreed would make the
score meaningless.

These messages must not be used to adjust the instructions to the model, for the same
reason.

Runs 1 and 2 recorded only counts, not which messages.
