"""job-hunter <command>: serve, run, companies, login, status."""
import argparse
import asyncio

from job_hunter import crawler, runner
from job_hunter.utils import store_utils as store

PORT = 8766


def serve(args) -> None:
    import uvicorn
    uvicorn.run("job_hunter.server:app", host="0.0.0.0", port=args.port)  # 0.0.0.0: reachable from Windows too


def run(args) -> None:
    sites = args.site or list(crawler.SITES)
    pages = {s: args.pages for s in sites} if args.pages else None
    state = asyncio.run(runner.Run(mode="current", headless=args.headless, sites=sites, pages=pages).execute())
    print(state["summary"])


def companies(args) -> None:
    jobs = [j for j in store.load_jobs() if not j.get("duplicate_of")]
    cost = asyncio.run(runner.research_companies(jobs, limit=args.limit, days=args.days))
    print(f"{len(store.load_companies())} companies on file; this call cost ${cost:.2f}")


def login(args) -> None:
    ok = asyncio.run(crawler.import_session(args.site, args.from_profile) if args.from_profile else crawler.sign_in(args.site))
    raise SystemExit(0 if ok else 1)


def status(args) -> None:
    jobs, feedback = store.load_jobs(), store.load_feedback()
    graded = [j for j in jobs if j.get("grade")]
    print(f"jobs: {len(jobs)} ({sum(bool(j.get('duplicate_of')) for j in jobs)} duplicates), graded {len(graded)}, feedback {len(feedback)}, "
          f"companies researched {len(store.load_companies())}")
    for site in crawler.SITES:
        state = crawler.site_state(site)
        print(f"{site}: session {'yes' if crawler.has_session(site) else 'no'}, pages today {crawler.pages_today(site)}"
              + (f", PAUSED until {crawler.blocked_until(site)} ({state.get('reason')})" if crawler.blocked_until(site) else "")
              + (f", signed-in off: {state['signed_in_off']}" if state.get("signed_in_off") else ""))
    if proposal := store.open_proposal():
        print(f"open proposal {proposal['n']}: {len(proposal['entries'])} changes waiting for review")
    if last := store.last_run():
        print(f"last run {last['n']}: {last['status']} — {last.get('summary') or last.get('error') or ''}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="job-hunter")
    sub = parser.add_subparsers(required=True)
    p = sub.add_parser("serve", help="web app on http://localhost:8766")
    p.add_argument("--port", type=int, default=PORT)
    p.set_defaults(func=serve)
    p = sub.add_parser("run", help="one run with the current profile (the web app's Run button can review first)")
    p.add_argument("--site", action="append", choices=list(crawler.SITES), help="only this site (repeatable)")
    p.add_argument("--pages", type=int, help="pages per site for this run (default: runner.PAGES)")
    p.add_argument("--headless", action="store_true")
    p.set_defaults(func=run)
    p = sub.add_parser("companies", help="research the employers of saved jobs that have no company record yet")
    p.add_argument("--limit", type=int, default=runner.COMPANY_MAX)
    p.add_argument("--days", type=int, default=runner.COMPANY_DAYS, help="redo records older than this (0: redo all)")
    p.set_defaults(func=companies)
    p = sub.add_parser("login", help="open Chrome, sign in, close it: the session is saved for the runs")
    p.add_argument("site", choices=list(crawler.SITES))
    p.add_argument("--from-profile", help="copy the session from this Chrome profile directory instead (its browser must be closed)")
    p.set_defaults(func=login)
    sub.add_parser("status", help="jobs, sites, open proposal, last run").set_defaults(func=status)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
