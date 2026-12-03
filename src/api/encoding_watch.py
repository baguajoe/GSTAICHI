"""Spots videos the background worker (tai-chi-company-worker on Render) is not picking up.

When a video is uploaded, the API queues an EncodingJob; the worker checks for queued jobs every 15 seconds.
A job still waiting after STALL_AFTER means the worker is not running (suspended, crashing, or failing to
deploy). This runs inside the API (its email loop), so it works exactly when the worker does not.
The admin is emailed once per stuck job; the Studio and the admin dashboard show a red warning until it starts.
"""
import os
from datetime import datetime, timedelta
from .models import db, EncodingJob, Video, User, SiteSettings
from .notify import email

STALL_AFTER = timedelta(hours=1)


def stalled_jobs(now=None):
    """Queued jobs for videos in "Processing" that the worker has not started for over STALL_AFTER, oldest first.
    (A job tried before and put back in the queue counts from its last start.)"""
    cutoff = (now or datetime.utcnow()) - STALL_AFTER
    return (EncodingJob.query.join(Video, Video.id == EncodingJob.video_id)
            .filter(EncodingJob.status == "queued", Video.status == "processing",
                    EncodingJob.created_at < cutoff,
                    (EncodingJob.started_at.is_(None)) | (EncodingJob.started_at < cutoff))
            .order_by(EncodingJob.created_at).all())


def job_is_stalled(job, video, now=None):
    """The same test as stalled_jobs, for one video's latest job (the Studio list)."""
    if job is None or video is None or job.status != "queued" or video.status != "processing":
        return False
    return (now or datetime.utcnow()) - (job.started_at or job.created_at) > STALL_AFTER


def _hours(delta):
    hours = delta.total_seconds() / 3600
    return f"{hours:.0f} hours" if hours < 48 else f"{hours / 24:.0f} days"


def stalled_summary(now=None):
    """[{video_id, title, waiting, since}] for the Studio and the admin dashboard."""
    now = now or datetime.utcnow()
    return [{"video_id": j.video_id, "title": j.video.title if j.video else f"Video {j.video_id}",
             "since": j.created_at, "waiting": _hours(now - (j.started_at or j.created_at))}
            for j in stalled_jobs(now)]


def _admin_addresses():
    settings = SiteSettings.get()
    if settings.notification_email:
        return [settings.notification_email]
    return [u.email for u in User.query.filter_by(role="admin", is_suspended=False).all()]


def alert_stalled(now=None):
    """Emails the admin about stuck jobs not reported yet. Returns how many jobs were in the email."""
    now = now or datetime.utcnow()
    new = [j for j in stalled_jobs(now) if j.stall_alerted_at is None]
    if not new:
        return 0
    settings = SiteSettings.get()
    api = (os.getenv("BACKEND_URL") or "").rstrip("/")
    lines = [f"- {j.video.title if j.video else j.video_id}: uploaded {j.created_at:%b %d %H:%M} UTC, "
             f"waiting {_hours(now - (j.started_at or j.created_at))}" for j in new]
    body = ("These videos are stuck in \"Processing\": the video worker has not started them.\n\n"
            + "\n".join(lines)
            + "\n\nThis almost always means the tai-chi-company-worker service on Render is suspended, crashing "
              "or failed to deploy. Open dashboard.render.com, click tai-chi-company-worker, and check its "
              "status and Logs. Resume it, or use Manual Deploy > Deploy latest commit. The videos start by "
              "themselves once it runs; nothing needs to be uploaded again.\n\n"
            + (f"Admin dashboard: {api}/admin/\n" if api else ""))
    sent = False
    for address in _admin_addresses():
        sent = email(address, f"[{settings.app_name}] {len(new)} video(s) stuck in Processing", body) or sent
    if sent:
        for j in new:
            j.stall_alerted_at = now
        db.session.commit()
    return len(new)
