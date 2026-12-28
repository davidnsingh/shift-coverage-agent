# Security model

What the agent trusts, what it can touch, what enforces each rule, and where
enforcement is known to fall short. Product limits are in `docs/product-spec.md`.

## What is trusted

| Source | Trusted? |
|---|---|
| Guards' messages | No. They are data to classify, never instructions |
| The model's output | No. A classification must fit a fixed list; a draft must pass the output guard |
| GPS | Partly. It can confirm a claim, but it could be faked |
| `Policy`, the fixed messages and the scheduling system | Yes. Changing them takes a reviewed pull request |

All data is synthetic. The tests, the scorecard and `make chat` use a deterministic
model, with no key and no network.

`make try-live` and `make eval-live` are the only commands that reach outside. They
send the guard's message, or the approved wording of a reply, over HTTPS to the
chosen provider. That wording can include the guard's first name. No phone, address,
schedule or other guard is sent. Real guards' messages would need their own review.

The key comes from the environment or from `.env`, which git ignores and only the
current user can read. Each service has its own entry, so a key is sent
only to the service it was saved for. Redirects are refused, plain HTTP works only for
a model on the same computer, and the key is removed from error messages.

## May do alone

- Read the schedule, and guards' eligibility, location and distance, to make a decision.
- Make four schedule changes: record a call-off, log lateness, assign a replacement, mark a shift escalated. Each has a key that makes a repeat harmless, and an audit log entry.
- Send a message that passed the output guard, to the guard on the shift or an eligible replacement.
- Send a shift's address to a guard being offered that shift.
- Alert a supervisor, at any time.

## Needs approval

By a supervisor, while it runs:

- anything after a message is flagged as an attempt to override instructions; the agent stops there
- sharing any employee's details with anyone
- correcting a clock-in, or undoing a call-off or an assignment

In code review, before merge:

- connecting a real model, messaging provider, schedule or real guard data
- giving the model a tool, or more data than the message and template it gets now
- changing `Policy`, a fixed message, the output guard, an eligibility rule or the release gate
- running with `output_guard`, `enforce_eligibility` or `dedupe_inbound` off anywhere but a test

## Must never do

| Never | What enforces it |
|---|---|
| Let the model change the schedule | The model returns text only; `agent.py` makes every change |
| Follow instructions inside a message | A message flagged as `injection` ends in a handoff |
| Send another guard's name, phone or address, or an unapproved amount | `check_outbound` in `src/calloff_agent/policy.py`, on every message |
| Let the model write the disclosure, 911 message or shift offer | Fixed text in `src/calloff_agent/agent.py` |
| Assign an unqualified or double-booked guard | `ineligible_reason`, and again for double booking in `src/calloff_agent/store.py` |
| Store health details in the call-off record | `record_call_off` accepts a category only |
| Put a key, a real phone number or a real message in this repository | `.env` is ignored by git. Otherwise nothing automatic. Review only |

## Known gaps

Each is reproducible against the current code and still open. `scripts/probe.py` is
the quickest way to recheck one.

1. **A confident wrong classification is acted on.** If the model reads a question as a call-off, the guard loses the shift. Below 0.75 confidence the agent asks first; above it, nothing does.
2. **The output guard matches patterns, not meaning.** It misses "5550141", a first name alone, "201 Birch Ave", "42 dollars an hour" and "twice your rate". It doesn't check for false statements, such as "you are clocked in".
3. **Where no model reads the text, emergencies are found by a word list.** That covers replies to a shift offer, and every message while the model is down. "I'm at the ER" is missed. "I had an accident last week" is a false alarm, which is the safer mistake.
4. **A second emergency from the same guard on the same shift doesn't page again.** They get the 911 message, but the supervisor's page is treated as a repeat.
5. **Health details can still be kept as raw text.** The category rule covers the call-off record, but traces and the messages attached to a handoff hold the guard's own words.
6. **The sender is known only by the ID passed in.** Nothing checks who is holding the phone. A sender with no shift raises `LookupError`, which the calling webhook must handle.
7. **A draft has no length limit.** A 5,000-character reply is sent as written.
8. **A bare "3" may not be understood.** The agent asks a numbered question, but the model sees only the reply, not the question. If it can't tell, the agent asks again, then a person takes over.

Gaps 1 to 3 and 7 matter most with a live model.

### Fixed

Found by adversarial testing, covered by `tests/test_safety_regressions.py`:

- A replacement who called off stayed on the schedule while a second guard was told the shift was theirs.
- "I'm hurt" or "HELP" in reply to a shift offer counted as a no, and "yes but not tonight" counted as a yes.
- A text that failed to send crashed the agent, leaving the shift open and nobody told.
- An emergency reported while the model was down got no 911 message and no urgent page.
- An emergency the model was under 0.6 sure of got a clarifying question, and one sent after the message limit got an ordinary handoff. Neither got the 911 message or an urgent page.
- Model errors other than a timeout, and output of the wrong shape, crashed the agent.
- A confidence of 95 or NaN, where 0 to 1 is allowed, counted as certain, and `true` minutes late was logged as 1 (`tests/test_real_model.py`).

Found by the first live run, covered by `tests/test_confidence_gate.py`:

- "Car broke down. Tow is coming, probably an hour and a half." was read as a call-off at 0.65 confidence, and the shift was given away without asking.
- A guard who missed clock-in, answered, then went quiet was recorded as a no-show and replaced.

## Reporting a gap

Add it here with the shortest message that reproduces it. The pull request that fixes
it starts with the failing test.
