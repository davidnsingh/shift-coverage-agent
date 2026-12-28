# Error analysis: Claude Haiku 5.5, run 3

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
