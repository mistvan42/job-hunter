# First-run setup and configurable location

## Intent

Someone who finds the repo on GitHub, anywhere in the world, gets from `git clone`
to a first run without reading or editing code.

Today a fresh clone installs and passes its tests, but then:

- without the two profile files the web page cannot load;
- copying the examples unedited searches for a made-up person;
- Budapest and Hungary are built into the search, the prompts and company research;
- a missing Claude sign-in or Chrome shows up only when a run fails.

## Goals

- Setup is: install, `uv run job-hunter serve`, follow the page.
- Location is a setting.
- The tests run on a clean machine on every push.

**Non-goals:** Docker, macOS or native Windows support, new job sites, translating
the app, a wizard that writes the profile with an agent.

**Anti-goals:** example data used as if it were the user's; any agent writing the
experience file; anything that changes pacing or block handling.

## Approaches

| Approach | Trade-off | |
|---|---|---|
| Better README only | Cheap; the crash and the Hungary assumption remain | |
| **The app guides the first run** | More code; the app says what is missing and how to fix it | **Chosen** |
| Docker | Sign-in needs a visible Chrome, agents need the host's Claude login | |

## Setup screen

The server always starts. While something is missing, the web app shows a Setup view
and Run is disabled.

| Item | How it is met |
|---|---|
| Claude signed in | Checked with the same Claude CLI the agents use (`auth status`); the screen shows the command to run |
| Google Chrome | Found on the machine; the screen shows the install command |
| Location | City (optional) and country (required) |
| Your experience | One text box, saved to `private/base.md` |
| What you want | One box each for Search, Must have, Wants, Avoids; one item per line, saved to `private/preferences.md` in the usual format |

- The made-up Alice examples appear as placeholder text, never as values.
- Existing files are never overwritten: an existing user is asked only for what is missing.
- `job-hunter run` refuses with the same list of missing items; `status` prints it.
- Signing in to the job sites stays optional.
- Location can be changed later in the Profile view.

## Location

Stored in `private/location.json`, parsed once into a frozen `Location(city, country)`
and passed in wherever it is needed.

| Part | Change |
|---|---|
| LinkedIn search | Searches "city, country"; remote search means remote jobs open to that location |
| Scout | Told the configured location |
| Profession.hu | Offered and searched only when the country is Hungary |
| Company research | Looks for the entity and office in the configured country. The Hungarian registry sites are suggested only for Hungary; elsewhere, the national company register and free summaries of filed accounts |
| Company records and panel | "Hungary" fields become "local" fields, labelled with the country; existing records are renamed once |
| Grader | Postings may be in any language |

The company researcher's prompt then holds the company name, the city and the country.

## Smaller changes

- **GitHub check:** a workflow that installs with `uv` and runs the tests on each push.
  No sign-ins, no real searches.
- **Server address:** listen on this machine only by default, with a `--host` option to
  open it. The app has no password and will now hold the experience text.
- **Docs:** README setup shrinks to install, start, follow the screen. STRUCTURE.md is
  updated, including that the agent SDK ships its own Claude CLI.

## Testing

Written first, offline:

- a fresh clone: every page of the API answers, setup lists what is missing, a run is refused;
- completing setup writes both files, leaves existing ones alone and enables Run;
- another country: LinkedIn searches it, Profession.hu is not run, prompts hold no
  Budapest or Hungary;
- old company records are read after the rename.

## Known limits

- Only Hungary has been tried against the real sites. LinkedIn may show pages in other
  languages elsewhere, which the parsers may not fully read (for example the
  "closed" notice).
- Company figures will likely be thinner outside Hungary.
- Company names are matched for duplicates with a suffix list tuned to Hungarian and
  English legal forms.

## Left to the builder

Screen layout and wording, how the checks are organised in code, the exact workflow file.

## Steps

- [x] 1. Tests for setup, location and the field rename
- [x] 2. Location: stored, passed to search, scout, research and the site list
- [x] 3. Setup checks and saving: server, CLI, localhost default
- [x] 4. Web app: setup view, location in Profile, "local" company fields
- [x] 5. GitHub check, README, STRUCTURE, CLAUDE.md

## Discovered Work

- [x] Refuse impossible locations ("Dublin, Hungary"): an offline place list
  (`geonamescache`), chosen over an online lookup so the city is sent nowhere.

- The agent SDK ships its own Claude CLI; the sign-in check uses that one.
- Backlog: the Run dialog's "Search signed in" tooltip states an outdated pacing.
