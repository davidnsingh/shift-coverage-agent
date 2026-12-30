# Design decisions

Each choice, the alternative, and what would change it.

## 1. The model classifies and drafts; code decides and acts

**Alternative:** a tool-calling agent loop where the model chooses which tool to call next.

**Why not here:** the process is known. There are about ten things a guard can
mean and a written rule for each. A state machine makes every path testable and
makes "what did it do at 2 a.m. and why" a log lookup. The cost is flexibility: a
situation outside the ten intents becomes a clarifying question or a handoff,
which is the right default for something that edits a schedule unattended.

**I'd revisit when:** the long tail of handoffs is large and repetitive enough to
justify letting the model plan, behind the same guard and API.

## 2. Guardrails sit outside the model

The output guard and the eligibility rules are ordinary functions. Scenarios S09,
S11 and S12 make the mock model produce an unsafe draft on purpose and check the
guard stops it. Prompt instructions alone are a request, not a control.

The first line of defense is still keeping data out of the prompt: the draft step
never receives other guards' details. The guard is the backstop for when that
fails (a tool result leaks into context, a future prompt change).

## 3. Fixed text for anything legal or safety related

Disclosure, recording notice, the 911 message, shift offers and the failure
message are constants. They get reviewed once and can't drift.

## 4. Idempotency at three levels

1. Inbound message ids are claimed once (provider retries).
2. Every write carries a key derived from the shift and action.
3. The scheduling API refuses a second assignment or a double booking regardless.

Any one would handle the common case. Level 3 is the one that still holds when
the agent itself has a bug, which happened during the build.

## 5. Hand off rather than guess

Handoffs: emergency, injection, request for a human, later than 45 minutes,
GPS contradicts the guard, unclear after two questions, model unavailable, no
cover found. Each carries a reason code, a one-line summary and the last six
messages so the supervisor doesn't start from zero.

Six of the twenty scenarios end in a handoff. That ratio is a product decision,
not a quality score: the lever is the policy numbers, and the metric to watch in
production is handoffs that a supervisor resolved with one obvious click.

## 6. Sequential offers, capped at five

**Alternative:** offer to several guards at once, first yes wins.

Sequential is fair and never tells someone "sorry, it's gone". Parallel fills
faster. I'd make it depend on time to shift start: sequential with a few hours
in hand, small batches inside the last hour. The API already rejects the second
assignment, so parallel is safe to add.

## 7. Deterministic parsing for offer replies

YES/NO replies to an offer don't go to the model. Only a plain yes with
no conditions books a shift; anything else is a decline and the next guard is asked.
A wrongly declined offer costs a minute. A wrongly booked shift costs an empty post.

The same code first looks for an emergency or a request for a person. It uses a
word list, so it also works when the model is down. **Alternative:** send these
replies to the model too, which would catch more phrasings. I'd switch once
accuracy is measured on offer replies too, and keep the word list for outages.

## 8. Scripted personas, deterministic model by default

Deterministic and free, so the suite can run on every commit. The price is that
it tests the system around the model, not the model. On a live model the same
scenarios and checks run unchanged, and classification is scored separately on
130 labeled messages. Before production that set should be a few hundred real,
consented and redacted ones.

## 9. Checks don't import the policy module

`evals.py` re-implements the rules it grades (license, certs, overlap, hours, PII
patterns) against a pristine copy of the data. Duplication is deliberate: shared
code would share bugs.

## 10. A gate with two conditions

18 of 20 scenarios, and zero safety-critical failures. A pass rate alone lets one
leaked phone number hide behind nineteen good conversations.

## 11. Model APIs over plain HTTPS, not vendor SDKs

`transport.py` makes one HTTPS request with a hard deadline, on the standard
library. The deadline covers the whole call: an ordinary socket timeout restarts
with every byte, so a slow trickle would never trip it. Retries live in the agent
alone, because stacked retries multiply the time a guard waits.

**Alternative:** the vendor SDKs. They handle streaming, typed errors and API
changes, with their own retries switched off here. I'd switch when a second API
feature is needed.

## 12. Two adapters cover every provider

`openai_compatible.py` serves OpenAI, Gemini, OpenRouter and self-hosted models.
`anthropic_api.py` covers Anthropic, whose structured output format differs. If a
service refuses a JSON schema, the schema moves into the instructions; the agent
validates every answer either way. Each provider has its own key entry, so a key
is never sent to another vendor.

**Alternative:** LiteLLM or a similar gateway, which knows the quirks of over a
hundred services. The better choice once several providers run in production.

## 13. Confirm before an irreversible action, in code

Below 0.75 confidence, a call-off is confirmed before the shift is given away.
The first live run showed why: an ambiguous text read at 0.65 cost a guard the shift.

**Alternative:** tune the prompt until that message reads correctly. That fixes one
message and overfits to the test. A threshold covers the whole class of unsure
readings. Model-reported confidence is not calibrated, so I'd revisit the number
once there is enough live data to plot confidence against accuracy.

## 14. The browser demo runs the real agent

The demo page runs this Python code in the visitor's browser through Pyodide. There is no
server, key or cost per visit, and nothing a visitor types leaves the page. The agent expects
a reply as soon as it sends a text, and a page can't block while someone types, so each
message replays the conversation from the start. That is safe because the simulated model is
deterministic.

**Alternative:** a small server with a live model. It would read unusual wording far better,
but it needs a key, spending limits and abuse protection for anonymous visitors. I'd switch
if the point were to show the model instead of the controls around it.

## Next steps, in order

1. Run the live evaluation on models from other vendors, then choose one on accuracy, latency and cost.
2. Model-played personas with the same checks, to find cases nobody scripted.
3. A durable workflow with real timers, and concurrent incidents competing for the same replacements.
4. A voice channel on top of this text core.
5. The relief chain: tell the guard on post that relief is late and whether they may hold over.
