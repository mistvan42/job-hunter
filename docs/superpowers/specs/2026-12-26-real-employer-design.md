# The real employer behind an ad

## Why

Some ads are posted by a job board or recruiter for another company. Today the poster
counts as the employer, so:

- the middleman's copy is not linked to the employer's own ad;
- the middleman gets researched (~$0.25), and its size and funding reach the grader.

**Goal:** know who the person would work for, and use that everywhere.
**Non-goals:** web search for missing originals; uncovering hidden clients; matching ads
whose titles differ; any extra page load on a job site.
**Anti-goal:** a guess shown as a fact.

## Behaviour

The Haiku check that reads each opened job also names the employer.

| The ad | `company` | `posted_by` | Card shows |
|---|---|---|---|
| Poster is the employer | poster | absent | Globex |
| Names another employer | that employer | poster | Globex (via JobBoard) |
| Recruiter, client not named | null | poster | employer not named (via JobBoard) |

- An employer whose name does not occur in the ad is a guess: treated as not named.
- Company research, grading and duplicates use `company`. With none, nothing is researched.
- The user's picks (saved, recommended) get the same question, but are never dropped or
  marked as screened.
- **Copies of one job** share employer (or poster, if not named) + title. One is the main
  card, chosen in this order: the user reacted to it; not screened out; the employer's own
  ad; found first. It links to its copies. A better copy found later takes over.
- A middleman's ad with a named employer and no copy from that employer says
  "original not found yet".
- **A middleman's saved ad must not make the employer's own ad "known" in search results**,
  or the original would never be opened. Search cards are compared by the name on the ad.

## Approaches

| Approach | Trade-off | |
|---|---|---|
| **One more field in the existing Haiku check** | No extra call for scouted jobs; one per pick | **Chosen** |
| Text patterns ("on behalf of") | Free, but per language and brittle | |
| Separate agent with web search | Finds some unsaved originals; extra cost, sends titles to a search engine | |

`company` holds the employer, instead of a new `employer` field beside it, so everything
that reads `company` is right without a change. Negative: the poster must be read from
`posted_by` where the ad itself matters (search cards).

## Evidence

Tried on 153 saved jobs (2026-12-26): both ads naming another employer were right, and gave
the same company in three repeats; 10 were flagged as "not named"; no wrong company was
named; one recruiter was missed. Only two positive cases, so this is encouraging, not proof.
Keep / drop varies between runs on borderline jobs with or without the new field, which is why
a screened-out copy never hides a kept one.
