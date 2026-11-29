"""Run the job runner once, by hand:  python -m scripts.run_jobs"""
from services import jobs

if __name__ == "__main__":
    result = jobs.run_with_lock()
    if result is None:
        print("Another runner is busy right now. Try again in a minute.")
    else:
        print(f"Jobs done: {result.jobs_done} · failed: {result.jobs_failed} · "
              f"missed deadlines marked: {result.missed_marked} · summary queued: {result.summary_queued} · "
              f"emails sent: {result.emails_sent}" + (f" ({result.emails_note})" if result.emails_note else ""))