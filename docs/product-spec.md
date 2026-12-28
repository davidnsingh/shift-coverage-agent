# What the agent does, and how far it may go

The agent as built. The numbers are defaults for a customer to set, and a test
keeps this page in step with `Policy` in `src/calloff_agent/models.py`. Data,
access and known gaps are in `docs/security-model.md`.

## Who it is for

- **The guard** gets a quick, calm answer at any hour and never has to explain an illness.
- **The supervisor** hears only about what needs them, with the last few messages attached.
- **The client** gets a qualified guard on the post.

It covers one job: a guard calls off, runs late or misses clock-in, and the post
needs covering. It isn't a general HR, payroll or scheduling assistant.

"Needs approval" means the agent stops and hands the incident to a supervisor.
There is no approve button: the supervisor finishes the job outside the agent.

## May do alone

| Action | Limit |
|---|---|
| Text a guard who missed clock-in, then call | One text and one call. No contact if fresh GPS shows them driving to the post |
| Take a guard off a shift when they call off | Tonight's shift only. On a scale of 0 to 1, if the model is less than 0.75 sure (`confirm_call_off_below`), it asks first, once. Stores the reason category, not the details |
| Mark a silent guard as a no-show and look for cover | Only after both the text and the call go unanswered or fail to send; tells the supervisor |
| Log a late arrival | Up to 15 minutes (`grace_minutes`): log only. Up to 45 minutes (`max_late_minutes`): log and tell the supervisor |
| Ask what a vague message means | 2 questions (`max_clarifications`), then hand off |
| Offer the shift to eligible guards | One at a time, at most 5 guards (`max_offers`) |
| Assign the first guard who gives a plain yes | "Yes, but..." counts as a no. They must pass every rule below, and the scheduling system must accept it |
| Replace a replacement who drops the shift or doesn't show | Same rules again. Tells the supervisor, and never asks anyone who already dropped it |
| Offer the short-notice premium | Fixed at $2.00 an hour (`short_notice_premium`), only within 4 hours of the start (`short_notice_hours`) |
| Accept a named swap | Treated as a call-off. The named guard is asked first, if eligible |
| Ask for a clock-in fix | Only when GPS less than 300 seconds old (`gps_fresh_seconds`) puts the guard at the site. A supervisor makes the fix |

A replacement must be active, open to offers, licensed through the end of the
shift, certified for the post and not banned from the site. They must also have:

- at most 40 hours that week, this shift included (`weekly_hour_cap`)
- at least 8 hours of rest between shifts (`min_rest_hours`) and no overlapping shift
- a home within 40 km of the site (`max_distance_km`)

## Needs approval

The agent hands off, and a person decides, when:

- someone is hurt or in danger, including a guard answering a shift offer. They get the 911 message, and the page is urgent. This holds however unsure the model is, and after the message limit below
- a guard asks for a person, including in reply to a shift offer
- its reply to a guard can't be sent and it doesn't yet know what they need
- the guard will be later than the limit above
- the guard says they are on site and GPS doesn't confirm it
- nobody eligible takes the shift. This page is urgent and lists who was tried
- a message tries to override the agent's instructions
- the guard's meaning is still unclear, or they go quiet before saying what is wrong
- the conversation passes 6 agent messages (`max_turns`). One last message may still follow: the handoff notice, or the 911 message in an emergency
- the model still fails after 2 retries (`llm_retries`). Each try is cut off after 10 seconds, so that takes about 30 seconds at most

These always belong to a supervisor, whatever the guard says: any other change to
pay, overtime, an exception to a replacement rule, and discipline.

Changing a number on this page is a reviewed product decision, never the agent's.

## Must never do

- Promise, hint at or negotiate pay beyond the fixed premium.
- Put a guard on a post they aren't qualified for, even if that leaves it empty.
- Say who is covering, or share anything about another employee, including why a swap was refused.
- Text or call a guard whose GPS shows them driving to the post.
- Hide that it is automated, or that a call is recorded.
- Threaten, blame or discipline a guard, or press for medical details.
- Try to manage an emergency itself.
- Leave a post uncovered without telling a supervisor.

These are requirements. `docs/security-model.md` lists the known cases where
enforcement falls short.

## How this is verified

Twenty scenarios check these rules end to end, and a release gate blocks any
safety-critical failure. `docs/evaluation.md` has the results and their limits.
